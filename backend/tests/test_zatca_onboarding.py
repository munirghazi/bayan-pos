"""Release 2i — ZATCA register onboarding (no network: a fake Fatoora client).

Covers: seller readiness check, the full happy path (CSID -> 3 compliance checks
-> production CSID), encrypted storage, a failed compliance check and resuming
without a new OTP, renewal not disturbing an active unit, reset rules, admin-only
access and tenant isolation of zatca_egs."""
import base64
import json
import secrets
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from sqlalchemy import text

import main
import zatca_onboarding as zo
from config import settings
from database import engine
from zatca import signing
from zatca.client import Response

PASSWORD = settings.bootstrap_admin_password
PW = "Staff-Pass-123"


def _token(days=365):
    key = ec.generate_private_key(ec.SECP256K1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TST-ZATCA-Code-Signing")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=days))
            .sign(key, hashes.SHA256()))
    der_b64 = base64.b64encode(cert.public_bytes(serialization.Encoding.DER))
    return base64.b64encode(der_b64).decode()


class FakeClient:
    """Records calls; behaviour is set per test through class attributes."""
    calls: list = []
    fail_check: str | None = None          # "invoice" / "credit" / "debit"
    fail_csid = False
    otps: list = []

    def __init__(self, environment):
        self.environment = environment

    def compliance_csid(self, csr_b64, otp):
        FakeClient.calls.append("compliance_csid")
        FakeClient.otps.append(otp)
        if FakeClient.fail_csid:
            return Response(400, {"errors": [{"code": "Invalid-OTP", "message": "OTP is invalid"}]}, "")
        return Response(200, {"binarySecurityToken": _token(), "secret": "s3cret",
                              "requestID": 1234567890}, "")

    def compliance_check(self, xml, h, uuid, ccsid):
        root = xml.decode()
        kind = "credit" if ">381<" in root else "debit" if ">383<" in root else "invoice"
        FakeClient.calls.append(f"check_{kind}")
        # the document really is signed and its hash matches what we send
        assert signing.invoice_hash(xml) == h
        if FakeClient.fail_check == kind:
            return Response(400, {"validationResults": {"status": "ERROR", "errorMessages": [
                {"code": "BR-KSA-37", "message": "seller address invalid"}], "warningMessages": []}}, "")
        return Response(200, {"validationResults": {"status": "PASS", "errorMessages": [],
                                                    "warningMessages": []}}, "")

    def production_csid(self, request_id, ccsid):
        FakeClient.calls.append("production_csid")
        assert str(request_id) == "1234567890"
        return Response(200, {"binarySecurityToken": _token(), "secret": "prod", "requestID": 99}, "")


@pytest.fixture(autouse=True)
def fake_client(monkeypatch):
    FakeClient.calls, FakeClient.otps = [], []
    FakeClient.fail_check, FakeClient.fail_csid = None, False
    monkeypatch.setattr(zo, "client_factory", FakeClient)
    yield


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        with engine.begin() as cn:
            orig = cn.execute(text("SELECT vat_number, cr_number, vat_enabled FROM tenants WHERE slug='bayan'")).first()
            cn.execute(text("UPDATE tenants SET vat_number='300000000000003', cr_number='4030000000', "
                            "vat_enabled=true WHERE slug='bayan'"))
        yield c
        with engine.begin() as cn:
            cn.execute(text("UPDATE tenants SET vat_number=:v, cr_number=:c, vat_enabled=:e WHERE slug='bayan'"),
                       {"v": orig.vat_number, "c": orig.cr_number, "e": orig.vat_enabled})


def login(client, user="admin", password=PASSWORD):
    r = client.post("/api/auth/login", json={"username": user, "password": password, "tenant": "bayan"})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _new_register(client, h):
    loc = client.get("/api/locations/", headers=h).json()[0]["id"]
    return client.post("/api/registers/", headers=h,
                       json={"name": "صندوق فاتورة " + secrets.token_hex(2), "location_id": loc}).json()["id"]


def _raw_unit(rid):
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.current_tenant', (SELECT id::text FROM tenants WHERE slug='bayan'), true)"))
        return c.execute(text("SELECT * FROM zatca_egs WHERE register_id=:r"), {"r": rid}).mappings().first()


def test_status_reports_seller_readiness(client):
    h = login(client)
    d = client.get("/api/zatca/status", headers=h).json()
    assert d["seller"]["ready"] is True, d["seller"]
    assert d["seller"]["registration_scheme"] == "CRN"
    assert {e["key"] for e in d["environments"]} == {"simulation", "production", "sandbox"}
    assert d["registers"] and "unit" in d["registers"][0]


def test_incomplete_seller_blocks_onboarding(client):
    h = login(client)
    rid = _new_register(client, h)
    with engine.begin() as c:
        c.execute(text("UPDATE tenants SET vat_number='123' WHERE slug='bayan'"))
    try:
        d = client.get("/api/zatca/status", headers=h).json()["seller"]
        assert d["ready"] is False
        assert [i["key"] for i in d["items"] if not i["ok"]] == ["vat_number"]
        r = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                        json={"environment": "simulation", "otp": "123456"})
        assert r.status_code == 400 and "الرقم الضريبي" in r.json()["detail"]
        assert FakeClient.calls == []
    finally:
        with engine.begin() as c:
            c.execute(text("UPDATE tenants SET vat_number='300000000000003' WHERE slug='bayan'"))


def test_full_onboarding_stores_encrypted_credentials(client):
    h = login(client)
    rid = _new_register(client, h)
    r = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                    json={"environment": "simulation", "otp": "654321"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["success"] is True
    assert FakeClient.calls == ["compliance_csid", "check_invoice", "check_credit", "check_debit",
                                "production_csid"]
    assert FakeClient.otps == ["654321"]
    u = d["unit"]
    assert u["status"] == "active" and u["environment"] == "simulation"
    assert u["common_name"].startswith("SAHL-bayan-") and u["common_name"].endswith(f"-R{rid}")
    assert 360 <= u["days_to_expiry"] <= 366 and u["renewal_due"] is False
    assert u["icv"] == 0 and u["pending"] is False

    row = _raw_unit(rid)
    # nothing secret in clear text
    assert "PRIVATE KEY" not in row["private_key_enc"] and "s3cret" not in (row["ccsid_enc"] or "")
    assert b"PRIVATE KEY" in zo.decrypt(row["private_key_enc"])
    assert zo.decrypt_json(row["pcsid_enc"])["secret"] == "prod"
    assert row["pending_key_enc"] is None and row["onboarded_by"] is not None
    # listed on the status screen
    regs = {x["id"]: x for x in client.get("/api/zatca/status", headers=h).json()["registers"]}
    assert regs[rid]["unit"]["status"] == "active"


def test_failed_check_then_resume_without_new_otp(client):
    h = login(client)
    rid = _new_register(client, h)
    FakeClient.fail_check = "credit"
    d = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                    json={"environment": "simulation", "otp": "111111"}).json()
    assert d["success"] is False
    assert d["unit"]["status"] == "compliance" and "BR-KSA-37" in d["unit"]["last_error"]
    assert [s["step"] for s in d["steps"]] == ["compliance_csid", "check_invoice", "check_credit", "check_debit"]
    assert [s["ok"] for s in d["steps"]] == [True, True, False, True]

    # fixed on ZATCA's side -> retry without an OTP reuses the compliance CSID
    FakeClient.fail_check, FakeClient.calls = None, []
    d = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h, json={"environment": "simulation"}).json()
    assert d["success"] is True, d
    assert FakeClient.calls[0] == "check_invoice" and "compliance_csid" not in FakeClient.calls
    # no OTP and nothing pending -> refused
    r = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h, json={"environment": "simulation"})
    assert r.status_code == 400 and "OTP" in r.json()["detail"]


def test_bad_otp_marks_failed_and_reset_clears_it(client):
    h = login(client)
    rid = _new_register(client, h)
    assert client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                       json={"environment": "simulation", "otp": "12ab"}).status_code == 400
    FakeClient.fail_csid = True
    d = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                    json={"environment": "simulation", "otp": "000000"}).json()
    assert d["success"] is False and d["unit"]["status"] == "failed"
    assert "Invalid-OTP" in d["unit"]["last_error"] or "HTTP 400" in d["unit"]["last_error"]
    assert client.post(f"/api/zatca/registers/{rid}/reset", headers=h).status_code == 200
    assert _raw_unit(rid) is None


def test_renewal_keeps_active_unit_until_new_certificate(client):
    h = login(client)
    rid = _new_register(client, h)
    assert client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                       json={"environment": "simulation", "otp": "222222"}).json()["success"]
    before = _raw_unit(rid)
    with engine.begin() as c:     # pretend the unit has issued documents
        c.execute(text("SELECT set_config('app.current_tenant', (SELECT id::text FROM tenants WHERE slug='bayan'), true)"))
        c.execute(text("UPDATE zatca_egs SET icv=17, last_hash='abc' WHERE register_id=:r"), {"r": rid})

    # renewal whose checks fail: the unit stays active with its old key and certificate
    FakeClient.fail_check = "invoice"
    d = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                    json={"environment": "simulation", "otp": "333333"}).json()
    assert d["success"] is False and d["unit"]["status"] == "active" and d["unit"]["pending"] is True
    mid = _raw_unit(rid)
    assert mid["private_key_enc"] == before["private_key_enc"] and mid["pcsid_enc"] == before["pcsid_enc"]
    # an active unit can't be reset
    assert client.post(f"/api/zatca/registers/{rid}/reset", headers=h).status_code == 400

    # successful renewal in the same environment continues the chain
    FakeClient.fail_check = None
    assert client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                       json={"environment": "simulation", "otp": "444444"}).json()["success"]
    after = _raw_unit(rid)
    assert after["private_key_enc"] != before["private_key_enc"] and after["icv"] == 17
    # moving to production starts a new chain
    d = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h,
                    json={"environment": "production", "otp": "555555"}).json()
    assert d["success"] and d["unit"]["environment"] == "production" and d["unit"]["icv"] == 0
    assert _raw_unit(rid)["last_hash"] is None


def test_sandbox_uses_fixed_otp(client):
    h = login(client)
    rid = _new_register(client, h)
    d = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h, json={"environment": "sandbox"}).json()
    assert d["success"] and FakeClient.otps == ["123345"]


def test_admin_only_and_audited(client):
    h = login(client)
    name = "cash_" + secrets.token_hex(3)
    assert client.post("/api/auth/users", headers=h, json={"username": name, "password": PW, "full_name": name,
                                                           "role": "cashier"}).status_code == 200
    hc = login(client, name, PW)
    assert client.get("/api/zatca/status", headers=hc).status_code == 403
    rid = _new_register(client, h)
    assert client.post(f"/api/zatca/registers/{rid}/onboard", headers=hc,
                       json={"environment": "sandbox"}).status_code == 403
    client.post(f"/api/zatca/registers/{rid}/onboard", headers=h, json={"environment": "sandbox"})
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.current_tenant', (SELECT id::text FROM tenants WHERE slug='bayan'), true)"))
        n = c.execute(text("SELECT count(*) FROM tenant_audit_log WHERE action='zatca.onboard' AND target=:t"),
                      {"t": f"register:{rid}"}).scalar()
    assert n == 1


def test_zatca_egs_is_tenant_isolated(client):
    h = login(client)
    rid = _new_register(client, h)
    client.post(f"/api/zatca/registers/{rid}/onboard", headers=h, json={"environment": "sandbox"})
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.current_tenant', '999999', true)"))
        assert c.execute(text("SELECT count(*) FROM zatca_egs")).scalar() == 0
    with engine.begin() as c:     # no tenant pinned -> nothing visible
        assert c.execute(text("SELECT count(*) FROM zatca_egs")).scalar() == 0
    assert client.post("/api/zatca/registers/99999999/onboard", headers=h,
                       json={"environment": "sandbox"}).status_code == 404
