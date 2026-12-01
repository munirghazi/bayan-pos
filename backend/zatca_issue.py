"""Release 2k — ZATCA Phase 2 milestone 3: sign every invoice and credit note at issue.

When the tenant's Phase 2 switch is on (tenant_settings.zatca_phase2):

* a sale / credit note must come from a register whose EGS unit is active
  (onboarded, certificate not expired) — otherwise it is refused;
* amounts follow ZATCA's rounding (line net = gross / 1.15 rounded, line VAT =
  net × 15% rounded, document VAT = Σnet × 15% rounded, payable = Σgross), so the
  printed invoice and the signed XML carry the same numbers;
* inside the SAME transaction as the document: the unit's row is locked, ICV + 1,
  PIH = the unit's last hash, the UBL XML is built and signed, the unit's chain is
  advanced and the signed document is stored in zatca_documents (the reporting
  outbox). Any failure rolls the whole sale back — no unsigned Phase 2 invoice exists;
* the receipt QR becomes the Phase 2 QR (9 tags incl. hash, signature, key).

Reporting the stored documents to ZATCA: zatca_reporting.py.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

import zatca_onboarding as zo
from zatca import signing, ubl
from zatca.constants import INITIAL_PIH

SIGN_MODE = zo.SIGN_MODE


def phase2_enabled(db: Session) -> bool:
    return bool(db.execute(text("SELECT zatca_phase2 FROM tenant_settings LIMIT 1")).scalar())


def active_unit(db: Session, register_id: int | None, lock: bool = True):
    """The register's active EGS unit (row-locked for the issuing transaction)."""
    if not register_id:
        raise HTTPException(status_code=400, detail=(
            "اختر الصندوق: الفواتير في المرحلة الثانية تصدر من صندوق مربوط بمنصة فاتورة"))
    row = db.execute(text(
        "SELECT * FROM zatca_egs WHERE register_id = :r" + (" FOR UPDATE" if lock else "")),
        {"r": register_id}).mappings().first()
    if row is None or row["status"] != "active" or not row["pcsid_enc"]:
        raise HTTPException(status_code=400, detail=(
            "هذا الصندوق غير مربوط بمنصة فاتورة. اربطه من الإعدادات ← «الربط مع منصة فاتورة» "
            "أو استخدم صندوقاً مربوطاً"))
    exp = row["cert_expires_at"]
    if exp is not None and exp <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail=(
            "انتهت شهادة هذا الصندوق لدى فاتورة — جدّدها من «الربط مع منصة فاتورة»"))
    return row


def _ubl_lines(lines: list[dict]) -> list[ubl.Line]:
    out = []
    for ln in lines:
        rate = Decimal(str(ln.get("vat_rate") or 0))
        if rate <= 0:
            raise HTTPException(status_code=400, detail=(
                f"الصنف «{ln['name']}» معفى أو بنسبة صفر: الأصناف المعفاة غير مدعومة بعد في فواتير "
                "المرحلة الثانية — تواصل مع الدعم"))
        out.append(ubl.Line(name=(ln["name"] or "صنف")[:250], quantity=Decimal(str(ln["quantity"])),
                            unit_price=Decimal(str(ln["price"])), vat_rate=rate))
    return out


def reprice(lines: list[dict]) -> tuple[list[dict], dict]:
    """ZATCA rounding for document lines. Each line dict needs name, quantity, price, vat_rate;
    line_total (gross) is unchanged, line_vat is ZATCA's. Returns (lines, totals)."""
    u = _ubl_lines(lines)
    t = ubl.compute(u)
    out = []
    for ln, ul in zip(lines, u):
        out.append({**ln, "line_total": ul.gross, "line_vat": ul.vat, "vat_rate": ul.vat_rate})
    totals = {"total": t["payable"], "vat_amount": t["tax_total"], "subtotal": t["line_extension"],
              "exempt_amount": Decimal("0.00"), "rounding": t["rounding"]}
    return out, totals


def sign_document(db: Session, unit, *, kind: str, number: str, uuid: str, issued_at: datetime,
                  lines: list[dict], payments: list[str], register_id: int | None,
                  billing_reference: str | None = None, reason: str | None = None) -> dict:
    """Build + sign the document with the unit's production certificate and advance the unit's
    chain. Must run inside the issuing transaction (unit locked), BEFORE the sale / return row is
    inserted (issued documents are immutable); store it with record_document() afterwards."""
    key = zo.decrypt(unit["private_key_enc"])
    pcsid = zo.decrypt_json(unit["pcsid_enc"])
    if not key or not pcsid:
        raise HTTPException(status_code=500, detail=(
            "تعذر قراءة شهادة الصندوق (هل تغيّر SECRET_KEY؟) — أعد ربط الصندوق بمنصة فاتورة"))
    creds = signing.Credentials.from_csid(key, pcsid["binarySecurityToken"])
    seller = zo.build_seller(db)
    cert_vat = signing.certificate_vat_number(creds.certificate())
    if cert_vat and cert_vat != seller.vat_number:
        if unit["environment"] == "sandbox":
            # ZATCA's developer sandbox issues every unit the same TEST certificate: its documents
            # must carry the certificate's test VAT number to be accepted (dry runs only).
            seller.vat_number = cert_vat
        else:
            raise HTTPException(status_code=400, detail=(
                f"الرقم الضريبي للمنشأة ({seller.vat_number}) لا يطابق شهادة الصندوق لدى فاتورة "
                f"({cert_vat}). أعد ربط الصندوق بعد تصحيح الرقم الضريبي"))
    icv = int(unit["icv"] or 0) + 1
    pih = unit["last_hash"] or INITIAL_PIH
    doc = ubl.Document(
        doc_type=kind, number=number, uuid=str(uuid), issued_at=issued_at, icv=icv, pih=pih,
        seller=seller, lines=_ubl_lines(lines),
        payments=[m for m in dict.fromkeys(payments) if m] or ["cash"],
        billing_reference=billing_reference, reason=reason)
    try:
        xml, totals = ubl.build(doc)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"تعذر إنشاء الفاتورة الإلكترونية: {e}")
    signed = signing.sign(xml, creds, mode=SIGN_MODE)
    db.execute(text("UPDATE zatca_egs SET icv = :icv, last_hash = :h, updated_at = now() WHERE id = :id"),
               {"icv": icv, "h": signed.invoice_hash, "id": unit["id"]})
    return {"qr": signed.qr, "icv": icv, "pih": pih, "invoice_hash": signed.invoice_hash,
            "xml": signed.xml.decode("utf-8"), "environment": unit["environment"], "egs_id": unit["id"],
            "register_id": register_id, "kind": kind, "number": number, "uuid": str(uuid),
            "total": totals["payable"], "vat": totals["tax_total"]}


def record_document(db: Session, z: dict, sale_id: int | None = None, return_id: int | None = None) -> None:
    """Store the signed document in the reporting outbox (same transaction)."""
    db.execute(text("""
        INSERT INTO zatca_documents (egs_id, register_id, environment, doc_kind, sale_id, return_id,
                                     number, uuid, icv, pih, invoice_hash, signed_xml, qr, total, vat)
        VALUES (:egs, :reg, :env, :kind, :sale, :ret, :num, :uuid, :icv, :pih, :hash, :xml, :qr,
                :total, :vat)"""),
        {"egs": z["egs_id"], "reg": z["register_id"], "env": z["environment"], "kind": z["kind"],
         "sale": sale_id, "ret": return_id, "num": z["number"], "uuid": z["uuid"], "icv": z["icv"],
         "pih": z["pih"], "hash": z["invoice_hash"], "xml": z["xml"], "qr": z["qr"],
         "total": z["total"], "vat": z["vat"]})


def set_phase2(db: Session, enabled: bool) -> dict:
    """Switch the tenant to (or back from) Phase 2 issuing."""
    if enabled:
        check = zo.seller_check(db)
        if not check["ready"]:
            missing = "، ".join(i["label"] for i in check["items"] if not i["ok"])
            raise HTTPException(status_code=400, detail=f"أكمل بيانات البائع أولاً: {missing}"
                                if missing else "المنشأة غير مسجلة في ضريبة القيمة المضافة")
        n = db.execute(text("SELECT count(*) FROM zatca_egs WHERE status = 'active'")).scalar()
        if not n:
            raise HTTPException(status_code=400, detail="اربط صندوقاً واحداً على الأقل بمنصة فاتورة أولاً")
    db.execute(text("UPDATE tenant_settings SET zatca_phase2 = :e, zatca_phase2_since = "
                    "CASE WHEN :e THEN COALESCE(zatca_phase2_since, now()) ELSE zatca_phase2_since END"),
               {"e": enabled})
    db.commit()
    return status(db)


def status(db: Session) -> dict:
    row = db.execute(text("SELECT zatca_phase2, zatca_phase2_since FROM tenant_settings LIMIT 1")).first()
    counts = dict(db.execute(text("SELECT status, count(*) FROM zatca_documents "
                                  "WHERE environment <> 'sandbox' GROUP BY status")).all())
    sandbox = dict(db.execute(text("SELECT status, count(*) FROM zatca_documents "
                                   "WHERE environment = 'sandbox' GROUP BY status")).all())
    unlinked = db.execute(text("""
        SELECT r.id, r.name FROM registers r
        LEFT JOIN zatca_egs e ON e.register_id = r.id AND e.status = 'active'
        WHERE r.is_active AND e.id IS NULL ORDER BY r.id""")).mappings().all()
    return {"enabled": bool(row and row[0]), "since": row[1].isoformat() if row and row[1] else None,
            "documents": {k: int(v) for k, v in counts.items()},
            "sandbox_documents": {k: int(v) for k, v in sandbox.items()},
            "registers_not_linked": [dict(r) for r in unlinked]}
