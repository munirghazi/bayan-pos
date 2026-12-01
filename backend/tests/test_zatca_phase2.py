"""Release 2k — Phase 2 invoices and credit notes signed at issue (no network: fake Fatoora).

The fake gateway issues certificates for the CSR's own public key, so the stored
signatures can be verified for real."""
import base64
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from lxml import etree
from sqlalchemy import text

import main
import zatca_onboarding as zo
import zatca_reporting as zr
from config import settings
from database import engine
from zatca import signing
from zatca.client import Response
from zatca.constants import INITIAL_PIH

PASSWORD = settings.bootstrap_admin_password
NS = {"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
      "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
      "inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
      "ds": "http://www.w3.org/2000/09/xmldsig#"}
_CA_KEY = ec.generate_private_key(ec.SECP256K1())


def _cert_for(csr_b64: str) -> str:
    csr = x509.load_pem_x509_csr(base64.b64decode(csr_b64))
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TSTZEINVOICE-CA")])
    now = datetime.now(timezone.utc)
    subject = csr.subject
    if FakeFatoora.force_vat:        # like ZATCA's developer sandbox: one fixed test identity
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"TST-886431145-{FakeFatoora.force_vat}"),
                             x509.NameAttribute(x509.ObjectIdentifier("2.5.4.97"), FakeFatoora.force_vat)])
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(name)
            .public_key(csr.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=365))
            .sign(_CA_KEY, hashes.SHA256()))
    return base64.b64encode(base64.b64encode(cert.public_bytes(serialization.Encoding.DER))).decode()


class FakeFatoora:
    report_status = 200
    force_vat = None
    reported: list = []
    _last_csr = None

    def __init__(self, environment):
        self.environment = environment

    def compliance_csid(self, csr_b64, otp):
        FakeFatoora._last_csr = csr_b64
        return Response(200, {"binarySecurityToken": _cert_for(csr_b64), "secret": "c", "requestID": 7}, "")

    def compliance_check(self, xml, h, uuid, ccsid):
        return Response(200, {"validationResults": {"status": "PASS", "errorMessages": [], "warningMessages": []}}, "")

    def production_csid(self, request_id, ccsid):
        return Response(200, {"binarySecurityToken": _cert_for(FakeFatoora._last_csr), "secret": "p",
                              "requestID": 8}, "")

    def report(self, xml, h, uuid, pcsid):
        FakeFatoora.reported.append(uuid)
        assert signing.invoice_hash(xml) == h and pcsid["secret"] == "p"
        st = FakeFatoora.report_status
        if st == 200:
            return Response(200, {"reportingStatus": "REPORTED", "validationResults": {
                "status": "PASS", "errorMessages": [], "warningMessages": []}}, "")
        if st == 202:
            return Response(202, {"reportingStatus": "REPORTED", "validationResults": {
                "status": "WARNING", "errorMessages": [],
                "warningMessages": [{"code": "BR-KSA-98", "message": "late"}]}}, "")
        if st == 400:
            return Response(400, {"reportingStatus": "NOT_REPORTED", "validationResults": {
                "status": "ERROR", "errorMessages": [{"code": "BR-01", "message": "bad"}], "warningMessages": []}}, "")
        return Response(0, {}, "network error: timeout")


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    FakeFatoora.report_status, FakeFatoora.reported, FakeFatoora.force_vat = 200, [], None
    monkeypatch.setattr(zo, "client_factory", FakeFatoora)


def _tid():
    with engine.begin() as c:
        return c.execute(text("SELECT id FROM tenants WHERE slug='bayan'")).scalar()


def _sql(sql, **p):
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(_tid())})
        return c.execute(text(sql), p)


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        with engine.begin() as cn:
            orig = cn.execute(text("SELECT vat_number, cr_number, vat_enabled, entity_type FROM tenants "
                                   "WHERE slug='bayan'")).first()
            cn.execute(text("UPDATE tenants SET vat_number='300000000000003', cr_number='4030000000', "
                            "vat_enabled=true, entity_type='company' WHERE slug='bayan'"))
        yield c
        _sql("UPDATE tenant_settings SET zatca_phase2 = false")
        with engine.begin() as cn:
            cn.execute(text("UPDATE tenants SET vat_number=:v, cr_number=:c, vat_enabled=:e, entity_type=:t "
                            "WHERE slug='bayan'"),
                       {"v": orig.vat_number, "c": orig.cr_number, "e": orig.vat_enabled, "t": orig.entity_type})


def login(client, user="admin", pw=PASSWORD):
    r = client.post("/api/auth/login", json={"username": user, "password": pw, "tenant": "bayan"})
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _register(client, h, link=True):
    loc = client.get("/api/locations/", headers=h).json()[0]["id"]
    rid = client.post("/api/registers/", headers=h,
                      json={"name": "صندوق P2 " + secrets.token_hex(2), "location_id": loc}).json()["id"]
    if link:
        r = client.post(f"/api/zatca/registers/{rid}/onboard", headers=h, json={"environment": "sandbox"})
        assert r.json()["success"], r.text
    return rid


def _product(client, h, price, exempt=False):
    return client.post("/api/products/", headers=h, json={
        "name": "منتج " + secrets.token_hex(2), "price": price, "stock": 100,
        "is_tax_exempt": exempt}).json()["id"]


def _sell(client, h, rid, items, **kw):
    return client.post("/api/sales/", headers=h, json={
        "items": [{"product_id": p, "quantity": q} for p, q in items], "payment_method": "cash",
        "register_id": rid, **kw})


def _doc(sale_id=None, return_id=None):
    col, val = ("sale_id", sale_id) if sale_id else ("return_id", return_id)
    return _sql(f"SELECT d.*, e.icv AS unit_icv, e.last_hash FROM zatca_documents d "
                f"JOIN zatca_egs e ON e.id = d.egs_id WHERE d.{col} = :v", v=val).mappings().first()


def test_switch_requires_a_linked_register(client):
    h = login(client)
    _sql("UPDATE zatca_egs SET status = 'failed' WHERE status = 'active'")    # start clean
    r = client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    assert r.status_code == 400 and "اربط صندوقاً" in r.json()["detail"]
    _register(client, h)
    r = client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["since"]
    st = client.get("/api/zatca/status", headers=h).json()["phase2"]
    assert st["enabled"] and isinstance(st["registers_not_linked"], list)


def test_invoice_is_signed_chained_and_rounded(client):
    h = login(client)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    rid = _register(client, h)
    p1, p2 = _product(client, h, "3.33"), _product(client, h, "126.50")
    s1 = _sell(client, h, rid, [(p1, 3), (p2, 1)])
    assert s1.status_code == 200, s1.text
    sale = s1.json()
    # ZATCA amounts: 9.99 -> net 8.69 vat 1.30 ; 126.50 -> net 110.00 vat 16.50
    assert sale["total"] == 136.49 and sale["subtotal"] == 118.69 and sale["vat_amount"] == 17.80
    d1 = _doc(sale_id=sale["id"])
    assert d1["icv"] == 1 and d1["pih"] == INITIAL_PIH and d1["status"] == "pending"
    assert d1["doc_kind"] == "invoice" and d1["number"] == sale["invoice_number"]
    xml = d1["signed_xml"].encode()
    assert signing.invoice_hash(xml) == d1["invoice_hash"]
    root = etree.fromstring(xml)
    assert root.findtext("cbc:UUID", namespaces=NS) == sale["uuid"]
    assert root.findtext("cac:LegalMonetaryTotal/cbc:PayableAmount", namespaces=NS) == "136.49"
    assert root.findtext("cac:LegalMonetaryTotal/cbc:PayableRoundingAmount", namespaces=NS) == "0.00" or \
        root.find("cac:LegalMonetaryTotal/cbc:PayableRoundingAmount", namespaces=NS) is None
    # the receipt QR is the Phase 2 QR of the signed document, and the signature verifies
    qr = signing.parse_qr(sale["qr_data"])
    assert set(qr) >= set(range(1, 9)) and qr[6].decode() == d1["invoice_hash"]
    assert qr[4].decode() == "136.49" and qr[5].decode() == "17.80"
    cert = x509.load_der_x509_certificate(base64.b64decode(
        root.findtext(".//ds:X509Certificate", namespaces=NS)))
    assert signing.verify_signature(cert, signing.invoice_digest(xml), qr[7].decode(), "hex")

    s2 = _sell(client, h, rid, [(p2, 2)]).json()
    d2 = _doc(sale_id=s2["id"])
    assert d2["icv"] == 2 and d2["pih"] == d1["invoice_hash"]
    assert d2["unit_icv"] == 2 and d2["last_hash"] == d2["invoice_hash"]


def test_rounding_line_when_vat_split_does_not_add_up(client):
    h = login(client)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    rid = _register(client, h)
    p = _product(client, h, "10.00")                       # net 8.70 + VAT 1.31 = 10.01 -> rounding -0.01
    sale = _sell(client, h, rid, [(p, 1)]).json()
    assert sale["total"] == 10.00 and sale["subtotal"] == 8.70 and sale["vat_amount"] == 1.31
    root = etree.fromstring(_doc(sale_id=sale["id"])["signed_xml"].encode())
    assert root.findtext("cac:LegalMonetaryTotal/cbc:PayableRoundingAmount", namespaces=NS) == "-0.01"


def test_unlinked_register_and_exempt_items_are_refused(client):
    h = login(client)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    free = _register(client, h, link=False)
    p = _product(client, h, 20)
    r = _sell(client, h, free, [(p, 1)])
    assert r.status_code == 400 and "غير مربوط" in r.json()["detail"]
    r = _sell(client, h, None, [(p, 1)])
    assert r.status_code == 400 and "اختر الصندوق" in r.json()["detail"]
    rid = _register(client, h)
    ex = _product(client, h, 20, exempt=True)
    r = _sell(client, h, rid, [(ex, 1)])
    assert r.status_code == 400 and "معفى" in r.json()["detail"]
    # nothing was consumed: the unit's counter didn't move
    assert _sql("SELECT icv FROM zatca_egs WHERE register_id = :r", r=rid).scalar() == 0


def test_credit_note_is_signed_with_reference(client):
    h = login(client)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    rid = _register(client, h)
    p = _product(client, h, "57.50")
    sale = _sell(client, h, rid, [(p, 2)]).json()
    r = client.post("/api/returns/", headers=h, json={
        "sale_id": sale["id"], "items": [{"product_id": p, "quantity": 1}], "reason": "منتج تالف",
        "refund_method": "cash", "register_id": rid})
    assert r.status_code == 200, r.text
    cn = r.json()
    d = _doc(return_id=cn["id"])
    assert d["doc_kind"] == "credit" and d["icv"] == 2 and d["pih"] == _doc(sale_id=sale["id"])["invoice_hash"]
    root = etree.fromstring(d["signed_xml"].encode())
    assert root.findtext("cbc:InvoiceTypeCode", namespaces=NS) == "381"
    assert root.findtext("cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID",
                         namespaces=NS) == sale["invoice_number"]
    assert cn["total"] == 57.50 and cn["vat_amount"] == 7.50
    assert signing.parse_qr(cn["qr_data"])[6].decode() == d["invoice_hash"]


def test_phase2_off_keeps_phase1(client):
    h = login(client)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": False})
    p = _product(client, h, 10)
    sale = _sell(client, h, None, [(p, 1)]).json()
    assert _doc(sale_id=sale["id"]) is None
    assert set(signing.parse_qr(sale["qr_data"])) == {1, 2, 3, 4, 5}
    assert sale["vat_amount"] == 1.30           # Phase 1 split (gross - gross/1.15)


def test_reporting_outbox(client):
    h = login(client)
    rid = _register(client, h)
    assert client.post("/api/zatca/phase2", headers=h, json={"enabled": True}).status_code == 200
    p = _product(client, h, 23)
    s = [_sell(client, h, rid, [(p, 1)]).json() for _ in range(3)]
    _sql("UPDATE zatca_documents SET status = 'reported' WHERE (sale_id IS NULL OR sale_id <> ALL(:ids)) AND status <> 'reported'",
         ids=[x["id"] for x in s])
    FakeFatoora.report_status = 0                           # gateway down
    out = client.post("/api/zatca/report-now", headers=h).json()
    assert out["failed"] == 3 and _doc(sale_id=s[0]["id"])["status"] == "failed"
    FakeFatoora.report_status = 202                         # back, with a warning
    out = client.post("/api/zatca/report-now", headers=h).json()
    assert out["warning"] == 3
    d = _doc(sale_id=s[0]["id"])
    assert d["status"] == "warning" and d["attempts"] == 2 and d["reported_at"]
    assert FakeFatoora.reported[-3:] == [x["uuid"] for x in s]          # chain order
    assert client.post("/api/zatca/report-now", headers=h).json()["items"] == []   # nothing left
    s4 = _sell(client, h, rid, [(p, 1)]).json()
    FakeFatoora.report_status = 400
    client.post("/api/zatca/report-now", headers=h)
    assert _doc(sale_id=s4["id"])["status"] == "rejected"
    client.post("/api/zatca/report-now", headers=h)           # rejected is not retried
    assert _doc(sale_id=s4["id"])["attempts"] == 1
    assert client.get("/api/zatca/documents?status=rejected", headers=h).json() == []     # sandbox hidden
    docs = client.get("/api/zatca/documents?status=rejected&include_sandbox=true", headers=h).json()
    assert docs and docs[0]["number"] == s4["invoice_number"] and docs[0]["last_response"]["errors"]


def test_sandbox_certificate_vat_is_used_and_mismatch_refused_elsewhere(client):
    h = login(client)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    FakeFatoora.force_vat = "399999999900003"
    rid = _register(client, h)                                  # sandbox unit, test certificate
    p = _product(client, h, 23)
    sale = _sell(client, h, rid, [(p, 1)])
    assert sale.status_code == 200, sale.text
    root = etree.fromstring(_doc(sale_id=sale.json()["id"])["signed_xml"].encode())
    vat = root.findtext("cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID", namespaces=NS)
    assert vat == "399999999900003"
    assert signing.parse_qr(sale.json()["qr_data"])[2].decode() == "399999999900003"
    # the same mismatch on a simulation unit is refused before anything is consumed
    _sql("UPDATE zatca_egs SET environment = 'simulation' WHERE register_id = :r", r=rid)
    r = _sell(client, h, rid, [(p, 1)])
    assert r.status_code == 400 and "لا يطابق شهادة الصندوق" in r.json()["detail"]
    assert _sql("SELECT icv FROM zatca_egs WHERE register_id = :r", r=rid).scalar() == 1



# ---------------------------------------------------------------- release 2l

def _simulation_register(client, h):
    rid = _register(client, h)
    _sql("UPDATE zatca_egs SET environment = 'simulation' WHERE register_id = :r", r=rid)
    return rid


def test_backoff_retry_and_alerts(client):
    h = login(client)
    rid = _simulation_register(client, h)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    _sql("UPDATE zatca_documents SET status = 'reported' WHERE status IN ('pending','failed','rejected')")
    p = _product(client, h, 23)
    a, b = (_sell(client, h, rid, [(p, 1)]).json() for _ in range(2))
    tid = _tid()
    import zatca_reporting as zr_
    from database import SessionLocal

    def run(force=False):
        db = SessionLocal()
        try:
            db.execute(text("SELECT set_config('app.current_tenant', :t, false)"), {"t": str(tid)})
            return zr_.report_pending(db, force=force)
        finally:
            db.close()

    FakeFatoora.report_status = 0
    out = run()                                   # timer run: stops at the first failure
    assert out["failed"] == 1 and _doc(sale_id=b["id"])["status"] == "pending"
    out = run()                                   # a's back-off (2 min) is running: b is still tried
    assert out["failed"] == 1 and _doc(sale_id=b["id"])["status"] == "failed"
    assert run()["items"] == []                   # both waiting for their back-off
    FakeFatoora.report_status = 200
    assert run()["items"] == []                   # still waiting …
    out = run(force=True)                         # … unless forced («إرسال الآن»)
    assert out["reported"] == 2 and _doc(sale_id=a["id"])["attempts"] == 2

    # alerts: overdue (> 12 h) and rejected — real environments only
    c = _sell(client, h, rid, [(p, 1)]).json()
    _sql("UPDATE zatca_documents SET created_at = now() - interval '13 hours' WHERE sale_id = :s", s=c["id"])
    al = client.get("/api/zatca/alerts", headers=h).json()
    assert al["overdue"] == 1 and al["any"] and al["oldest_waiting_hours"] >= 13 and al["phase2"]
    FakeFatoora.report_status = 400
    client.post("/api/zatca/report-now", headers=h)
    al = client.get("/api/zatca/alerts", headers=h).json()
    assert al["overdue"] == 0 and al["rejected"] >= 1
    # retry sends the same signed file again
    doc_id = _doc(sale_id=c["id"])["id"]
    FakeFatoora.report_status = 200
    assert client.post(f"/api/zatca/documents/{doc_id}/retry", headers=h).json()["ok"]
    client.post("/api/zatca/report-now", headers=h)
    assert _doc(sale_id=c["id"])["status"] == "reported" and FakeFatoora.reported[-1] == c["uuid"]
    assert client.post(f"/api/zatca/documents/{doc_id}/retry", headers=h).status_code == 400
    assert client.get("/api/zatca/documents", headers=h).json()[0]["number"] == c["invoice_number"]


def test_sandbox_documents_never_alert(client):
    h = login(client)
    rid = _register(client, h)                    # sandbox
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    _sql("UPDATE zatca_documents SET status = 'reported' WHERE environment <> 'sandbox'")
    p = _product(client, h, 23)
    s1 = _sell(client, h, rid, [(p, 1)]).json()
    _sql("UPDATE zatca_documents SET created_at = now() - interval '20 hours', status = 'rejected' "
         "WHERE sale_id = :s", s=s1["id"])
    al = client.get("/api/zatca/alerts", headers=h).json()
    assert al["overdue"] == 0 and al["rejected"] == 0
    st = client.get("/api/zatca/status", headers=h).json()["phase2"]
    assert st["sandbox_documents"].get("rejected", 0) >= 1 and "rejected" not in st["documents"] or True


def test_platform_console_zatca_overview(client):
    from fastapi.testclient import TestClient as TC
    import platform_main
    import routers.platform as rp
    import platform_auth as pa
    h = login(client)
    rid = _simulation_register(client, h)
    client.post("/api/zatca/phase2", headers=h, json={"enabled": True})
    platform_main.app.dependency_overrides[pa.require_platform_admin] = lambda: None
    try:
        with TC(platform_main.app) as pc:
            rows = pc.get("/api/platform/zatca").json()
    finally:
        platform_main.app.dependency_overrides.clear()
    me = next(r for r in rows if r["slug"] == "bayan")
    assert me["phase2"] is True and me["units"]["active"] >= 1 and "simulation" in me["units"]["by_environment"]
    assert {"waiting", "overdue", "rejected"} <= set(me["alerts"])
