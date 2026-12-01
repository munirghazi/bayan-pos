"""Release 2i — ZATCA Phase 2 milestone 2: register (EGS unit) onboarding.

One register = one EGS unit with its own key, certificate, invoice counter and
hash chain. Onboarding a unit, as Fatoora requires:

    1. new secp256k1 key + CSR (CN/serial unique to the register)
    2. OTP from the Fatoora portal       -> compliance CSID
    3. sign a sample simplified invoice, credit note and debit note with the
       tenant's real seller data          -> compliance checks (all must pass)
    4. production CSID                    -> the unit is active

Keys and CSIDs are stored Fernet-encrypted (key derived from SECRET_KEY: rotating
SECRET_KEY means onboarding every register again). A renewal or a move from
simulation to production never disturbs a working unit: the new key waits in
pending_key_enc until its production CSID is issued.

`client_factory` exists for tests (no network); production uses FatooraClient.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import uuid as _uuid
from datetime import datetime, timezone
from decimal import Decimal

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text
from sqlalchemy.orm import Session

from tenancy import get_secret_key
from zatca import csr as zcsr
from zatca import signing, ubl
from zatca.client import FatooraClient
from zatca.constants import INITIAL_PIH, SANDBOX_OTP

ENVIRONMENTS = {
    "simulation": "محاكاة (بوابة المحاكاة في فاتورة)",
    "production": "إنتاج (الربط الفعلي)",
    "sandbox": "بيئة المطورين (للتجربة فقط — رمز OTP ثابت 123345)",
}
SIGN_MODE = "hex"          # passed ZATCA's sandbox (release 2h)
client_factory = FatooraClient


class OnboardingError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


# ----------------------------------------------------------------- vault

def _fernet() -> Fernet:
    key = hmac.new(get_secret_key().encode(), b"zatca-egs-v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(raw: str | bytes | None) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.encode()
    return _fernet().encrypt(raw).decode()


def decrypt(token: str | None) -> bytes | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode())
    except InvalidToken:
        return None


def decrypt_json(token: str | None) -> dict | None:
    raw = decrypt(token)
    return json.loads(raw) if raw else None


# ----------------------------------------------------------------- seller

_CHECKS = [
    # key, label, where it is maintained
    ("vat_number", "الرقم الضريبي (15 رقماً يبدأ وينتهي بـ 3)", "platform"),
    ("registration", "رقم السجل التجاري أو الرقم الموحد أو رقم الترخيص", "platform"),
    ("name", "الاسم النظامي للمنشأة", "platform"),
    ("street_name", "اسم الشارع", "settings"),
    ("building_number", "رقم المبنى (4 أرقام)", "settings"),
    ("district", "الحي", "settings"),
    ("city", "المدينة", "settings"),
    ("postal_code", "الرمز البريدي (5 أرقام)", "settings"),
    ("additional_number", "الرقم الفرعي (4 أرقام، اختياري)", "settings"),
]


def _registration(s: dict) -> tuple[str | None, str]:
    """(identifier, ZATCA scheme) — CR first, then the unified number, then a licence."""
    if s.get("cr_number"):
        return s["cr_number"], "CRN"
    if s.get("unified_number"):
        return s["unified_number"], "700"
    if s.get("license_number"):
        return s["license_number"], "OTH"
    return None, "CRN"


def seller_check(db: Session) -> dict:
    """Is the tenant's seller identity complete enough for ZATCA Phase 2?"""
    from invoicing import seller_snapshot
    s = seller_snapshot(db)
    reg, scheme = _registration(s)
    vat = (s.get("vat_number") or "").strip()
    values = {
        "vat_number": vat,
        "registration": reg,
        "name": s.get("name"),
        "street_name": s.get("street_name"),
        "building_number": s.get("building_number"),
        "district": s.get("district"),
        "city": s.get("city"),
        "postal_code": s.get("postal_code"),
        "additional_number": s.get("additional_number"),
    }
    ok = {
        "vat_number": bool(re.fullmatch(r"3\d{13}3", vat)),
        "registration": bool(reg),
        "name": bool((s.get("name") or "").strip()),
        "street_name": bool((s.get("street_name") or "").strip()),
        "building_number": bool(re.fullmatch(r"\d{4}", s.get("building_number") or "")),
        "district": bool((s.get("district") or "").strip()),
        "city": bool((s.get("city") or "").strip()),
        "postal_code": bool(re.fullmatch(r"\d{5}", s.get("postal_code") or "")),
        "additional_number": (not s.get("additional_number"))
                             or bool(re.fullmatch(r"\d{4}", s.get("additional_number") or "")),
    }
    items = [{"key": k, "label": label, "where": where, "value": values[k], "ok": ok[k]}
             for k, label, where in _CHECKS]
    vat_enabled = bool(s.get("vat_registered"))
    return {
        "ready": vat_enabled and all(i["ok"] for i in items),
        "vat_enabled": vat_enabled,
        "items": items,
        "registration_scheme": scheme,
    }


def build_seller(db: Session) -> ubl.Seller:
    from invoicing import seller_snapshot
    s = seller_snapshot(db)
    reg, scheme = _registration(s)
    return ubl.Seller(
        name=s.get("name") or "", vat_number=(s.get("vat_number") or "").strip(), crn=reg or "",
        crn_scheme=scheme, street=s.get("street_name") or "", building=s.get("building_number") or "",
        additional_number=s.get("additional_number") or None, district=s.get("district") or "",
        city=s.get("city") or "", postal_code=s.get("postal_code") or "")


# ----------------------------------------------------------------- units

def _tenant_slug(db: Session) -> str:
    return db.execute(text(
        "SELECT slug FROM tenants WHERE id = NULLIF(current_setting('app.current_tenant', true), '')::integer"
    )).scalar() or "tenant"


def unit_names(db: Session, register) -> tuple[str, str]:
    """(common name, serial number) — unique per register, stable across renewals."""
    code = (register.location.code if register.location else None) or f"L{register.location_id}"
    slug = re.sub(r"[^A-Za-z0-9-]", "", _tenant_slug(db))[:20] or "T"
    cn = f"SAHL-{slug}-{code}-R{register.id}"[:64]
    serial = f"1-Sahl|2-POS|3-{slug}-{register.id}"[:64]
    return cn, serial


def _cert_expiry(token: str):
    cert = signing.Credentials.from_csid(b"", token).certificate()
    exp = getattr(cert, "not_valid_after_utc", None)
    if exp is None:
        exp = cert.not_valid_after.replace(tzinfo=timezone.utc)
    return exp, format(cert.serial_number, "x")


def _sample_docs(seller: ubl.Seller, start_icv: int):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    tag = _uuid.uuid4().hex[:6].upper()
    inv_no = f"CMP-{tag}-1"
    lines = [ubl.Line("صنف تجريبي", Decimal("2"), Decimal("115.00")),
             ubl.Line("صنف تجريبي 2", Decimal("3"), Decimal("3.33"))]       # exercises halala rounding
    yield "invoice", ubl.Document("invoice", inv_no, str(_uuid.uuid4()), now, start_icv, None,
                                  seller, lines, payments=["cash"])
    yield "credit", ubl.Document("credit", f"CMP-{tag}-2", str(_uuid.uuid4()), now, start_icv + 1, None,
                                 seller, [ubl.Line("صنف تجريبي", Decimal("1"), Decimal("115.00"))],
                                 payments=["cash"], billing_reference=inv_no, reason="إرجاع صنف")
    yield "debit", ubl.Document("debit", f"CMP-{tag}-3", str(_uuid.uuid4()), now, start_icv + 2, None,
                                seller, [ubl.Line("فرق سعر", Decimal("1"), Decimal("10.00"))],
                                payments=["cash"], billing_reference=inv_no, reason="تصحيح سعر")


def _step(name: str, r) -> dict:
    m = r.messages()
    vr = r.data.get("validationResults") or {}
    status = vr.get("status") or r.data.get("reportingStatus") or r.data.get("dispositionMessage") or ""
    errors = m["errorMessages"][:]
    if not r.ok and not errors:
        detail = r.data.get("message") or r.data.get("errors") or (r.text or "")[:300]
        errors.append(f"HTTP {r.status}: {detail}")
    return {"step": name, "http": r.status, "status": status, "ok": r.ok and status != "ERROR",
            "errors": errors, "warnings": m["warningMessages"]}


def get_unit(db: Session, register_id: int):
    return db.execute(text("SELECT * FROM zatca_egs WHERE register_id = :r"), {"r": register_id}).mappings().first()


def _ensure_row(db: Session, register, environment: str):
    row = get_unit(db, register.id)
    if row is None:
        cn, serial = unit_names(db, register)
        db.execute(text("""INSERT INTO zatca_egs (register_id, environment, common_name, serial_number)
                           VALUES (:r, :e, :cn, :sn)"""),
                   {"r": register.id, "e": environment, "cn": cn, "sn": serial})
        db.commit()
    # serialise concurrent attempts on the same register (released at the final commit)
    return db.execute(text("SELECT * FROM zatca_egs WHERE register_id = :r FOR UPDATE NOWAIT"),
                      {"r": register.id}).mappings().first()


def onboard(db: Session, register, environment: str, otp: str | None, user=None) -> dict:
    """Run the onboarding steps for one register. Commits; returns the unit summary + steps."""
    if environment not in ENVIRONMENTS:
        raise OnboardingError("بيئة غير معروفة")
    check = seller_check(db)
    if not check["vat_enabled"]:
        raise OnboardingError("المنشأة غير مسجلة في ضريبة القيمة المضافة — الربط مع فاتورة غير مطلوب")
    if not check["ready"]:
        missing = "، ".join(i["label"] for i in check["items"] if not i["ok"])
        raise OnboardingError(f"أكمل بيانات البائع أولاً: {missing}")
    if not register.is_active:
        raise OnboardingError("الصندوق موقوف")
    otp = (otp or "").strip() or None
    if environment == "sandbox" and not otp:
        otp = SANDBOX_OTP
    if otp is not None and not re.fullmatch(r"\d{6}", otp):
        raise OnboardingError("رمز OTP يتكون من 6 أرقام")

    try:
        row = _ensure_row(db, register, environment)
    except Exception:
        db.rollback()
        raise OnboardingError("عملية ربط أخرى جارية لهذا الصندوق — انتظر حتى تنتهي", 409)

    seller = build_seller(db)
    client = client_factory(environment)
    steps: list[dict] = []
    upd: dict = {}

    # ---- 1. key + CSR + compliance CSID (or resume a pending one)
    resuming = otp is None
    if resuming:
        if not (row["pending_key_enc"] and row["ccsid_enc"] and row["pending_environment"] == environment):
            db.rollback()
            raise OnboardingError("أدخل رمز OTP من بوابة فاتورة")
        key = decrypt(row["pending_key_enc"])
        ccsid = decrypt_json(row["ccsid_enc"])
        if not key or not ccsid:
            db.rollback()
            raise OnboardingError("تعذر فك تشفير بيانات الصندوق — أعد الربط برمز OTP جديد")
    else:
        key = zcsr.new_private_key()
        info = zcsr.CsrInfo(
            common_name=row["common_name"], serial_number=row["serial_number"],
            vat_number=seller.vat_number, org_name=seller.name[:64],
            org_unit=(register.location.name if register.location else "Main")[:64],
            location=seller.city[:64], industry="Retail")
        if seller.vat_number[10:11] == "1":                   # VAT group: OU must be the 10-digit TIN
            info.org_unit = seller.vat_number[:10]
        csr_b64 = zcsr.build_csr(key, info, environment)
        r = client.compliance_csid(csr_b64, otp)
        st = _step("compliance_csid", r)
        steps.append(st)
        if not r.ok or "binarySecurityToken" not in r.data:
            st["ok"] = False
            return _finish(db, register, row, steps, {"last_error": _first_error(st)})
        ccsid = {k: r.data.get(k) for k in ("binarySecurityToken", "secret", "requestID")}
        upd.update(pending_key_enc=encrypt(key), csr=csr_b64, ccsid_enc=encrypt(json.dumps(ccsid)),
                   compliance_request_id=str(ccsid.get("requestID") or ""), pending_environment=environment)
        if row["status"] != "active":
            upd.update(status="compliance", environment=environment)

    # ---- 2. compliance checks with the tenant's real seller data
    creds = signing.Credentials.from_csid(key, ccsid["binarySecurityToken"])
    pih, all_ok = INITIAL_PIH, True
    for kind, doc in _sample_docs(seller, 1):
        doc.pih = pih
        xml, _ = ubl.build(doc)
        signed = signing.sign(xml, creds, mode=SIGN_MODE)
        r = client.compliance_check(signed.xml, signed.invoice_hash, doc.uuid, ccsid)
        st = _step({"invoice": "check_invoice", "credit": "check_credit", "debit": "check_debit"}[kind], r)
        if st["status"] not in ("PASS", "WARNING"):
            st["ok"] = False
        steps.append(st)
        all_ok = all_ok and st["ok"]
        pih = signed.invoice_hash
    if not all_ok:
        bad = next(s for s in steps if not s["ok"])
        upd["last_error"] = _first_error(bad)
        if row["status"] != "active":
            upd["status"] = "compliance"
        return _finish(db, register, row, steps, upd)

    # ---- 3. production CSID
    r = client.production_csid(ccsid.get("requestID"), ccsid)
    st = _step("production_csid", r)
    steps.append(st)
    if not r.ok or "binarySecurityToken" not in r.data:
        st["ok"] = False
        upd["last_error"] = _first_error(st)
        if row["status"] != "active":
            upd["status"] = "compliance"
        return _finish(db, register, row, steps, upd)

    pcsid = {k: r.data.get(k) for k in ("binarySecurityToken", "secret", "requestID")}
    expires, serial = _cert_expiry(pcsid["binarySecurityToken"])
    upd.update(status="active", private_key_enc=encrypt(key), pending_key_enc=None, pending_environment=None,
               pcsid_enc=encrypt(json.dumps(pcsid)), cert_expires_at=expires, cert_serial=serial,
               environment=environment, last_error=None, onboarded_at=datetime.now(timezone.utc),
               onboarded_by=getattr(user, "id", None))
    # a new environment starts a new chain; a renewal in the same environment continues it
    if row["status"] != "active" or row["environment"] != environment:
        upd.update(icv=0, last_hash=None)
    return _finish(db, register, row, steps, upd, success=True)


def _first_error(step: dict) -> str:
    return (step["errors"] or [f"{step['step']}: HTTP {step['http']}"])[0][:500]


def _finish(db, register, row, steps, upd, success=False) -> dict:
    upd = dict(upd)
    if not success and "status" not in upd and row["status"] in ("new", "failed"):
        upd["status"] = "failed"
    upd["last_result"] = json.dumps(steps, ensure_ascii=False)
    sets = ", ".join(f"{k} = :{k}" for k in upd) + ", updated_at = now()"
    sets = sets.replace("last_result = :last_result", "last_result = CAST(:last_result AS jsonb)")
    db.execute(text(f"UPDATE zatca_egs SET {sets} WHERE id = :id"), {**upd, "id": row["id"]})
    db.commit()
    return {"success": success, "steps": steps, "unit": summary(get_unit(db, register.id))}


def reset(db: Session, register_id: int) -> None:
    """Forget a unit that is NOT active (a stuck/failed attempt). Active units are never deleted here."""
    row = get_unit(db, register_id)
    if row is None:
        return
    if row["status"] == "active":
        raise OnboardingError("لا يمكن حذف صندوق مربوط فعلياً — جدّد الشهادة بدلاً من ذلك")
    db.execute(text("DELETE FROM zatca_egs WHERE id = :i"), {"i": row["id"]})
    db.commit()


def summary(row) -> dict | None:
    if row is None:
        return None
    exp = row["cert_expires_at"]
    days = (exp - datetime.now(timezone.utc)).days if exp else None
    return {
        "status": row["status"],
        "environment": row["environment"],
        "environment_label": ENVIRONMENTS.get(row["environment"]),
        "common_name": row["common_name"],
        "serial_number": row["serial_number"],
        "cert_expires_at": exp.isoformat() if exp else None,
        "days_to_expiry": days,
        "renewal_due": days is not None and days <= 30,
        "icv": row["icv"],
        "pending": bool(row["pending_key_enc"]),
        "pending_environment": row["pending_environment"],
        "last_error": row["last_error"],
        "last_result": row["last_result"],
        "onboarded_at": row["onboarded_at"].isoformat() if row["onboarded_at"] else None,
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }
