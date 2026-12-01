"""Release 2j — supplier VAT status, consignment pricing models, customer returns of
consigned goods, period statements and payouts with the supplier's document."""
import secrets
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import main
from config import settings
from database import engine

PW = settings.bootstrap_admin_password


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def login(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": PW, "tenant": "bayan"})
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def tag():
    return secrets.token_hex(3)


def _consignor(client, h, **kw):
    body = {"name": "مورّد أمانة " + tag(), **kw}
    r = client.post("/api/consignment/consignors", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _intake(client, h, cid, **line):
    line = {"item_name": "صنف " + tag(), "qty": 3, "unit_price": 115, **line}
    r = client.post("/api/consignment/intake", headers=h, json={"consignor_id": cid, "lines": [line]})
    assert r.status_code == 200, r.text
    lot = client.get(f"/api/consignment/stock?consignor_id={cid}", headers=h).json()[0]
    return r.json(), lot


def _sell(client, h, lot, qty):
    r = client.post("/api/sales/", headers=h, json={
        "items": [{"product_id": lot["product_id"], "quantity": qty, "consignment_item_id": lot["id"]}],
        "payment_method": "cash"})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- suppliers

def test_required_documents_follow_vat_and_registration(client):
    h = login(client)
    def missing(**kw):
        sid = client.post("/api/suppliers/", headers=h, json={"name": "م " + tag(), **kw}).json()["id"]
        return set(client.get(f"/api/suppliers/{sid}/compliance", headers=h).json()["missing"]), sid
    assert missing()[0] == {"cr", "national_address"}                         # not VAT-registered
    assert missing(vat_registered=True)[0] == {"cr", "vat", "national_address"}
    assert missing(registration_type="freelance")[0] == {"freelance", "national_address"}
    m, sid = missing(registration_type="individual")
    assert m == {"national_address"}
    assert client.post("/api/suppliers/", headers=h, json={"name": "x", "registration_type": "bad"}).status_code == 400
    # switching to VAT-registered later adds the VAT certificate requirement
    d = client.put(f"/api/suppliers/{sid}", headers=h, json={"vat_registered": True}).json()
    assert d["vat_registered"] is True and "vat" in {x["doc_type"] for x in d["compliance"]["documents"]}


def test_purchase_order_vat_depends_on_supplier(client):
    h = login(client)
    pid = client.post("/api/products/", headers=h, json={"name": "منتج " + tag(), "price": 10}).json()["id"]
    from tests.test_purchase_orders import make_supplier
    sid = make_supplier(client, h, compliant=True)               # VAT-registered + documents
    po = client.post("/api/purchase-orders/", headers=h, json={
        "supplier_id": sid, "lines": [{"product_id": pid, "quantity": 4, "unit_cost": 25}]}).json()
    assert po["total"] == 100.0 and po["vat_amount"] == 15.0 and po["grand_total"] == 115.0
    assert po["supplier_vat_registered"] is True
    # the same supplier, not registered: no VAT on top
    client.put(f"/api/suppliers/{sid}", headers=h, json={"vat_registered": False})
    po = client.get(f"/api/purchase-orders/{po['id']}", headers=h).json()
    assert po["vat_amount"] == 0 and po["grand_total"] == 100.0


# ---------------------------------------------------------------- consignors

def test_linked_supplier_gives_its_name(client):
    h = login(client)
    sid = client.post("/api/suppliers/", headers=h, json={"name": "زركشات " + tag(), "vat_registered": True}).json()
    c = client.post("/api/consignment/consignors", headers=h, json={"supplier_id": sid["id"]}).json()
    assert c["name"] == sid["name"] and c["supplier_id"] == sid["id"] and c["vat_registered"] is True
    assert client.post("/api/consignment/consignors", headers=h, json={}).status_code == 400


def test_consignor_creates_its_supplier_with_vat(client):
    h = login(client)
    c = _consignor(client, h, vat_registered=True, vat_number="310000000000003", registration_type="cr")
    assert c["supplier_id"] and c["vat_registered"] is True and c["vat_number"] == "310000000000003"
    assert "السجل التجاري" in c["missing_documents"]
    bad = client.post("/api/consignment/consignors", headers=h,
                      json={"name": "x" + tag(), "vat_registered": True, "vat_number": "123"})
    assert bad.status_code == 400
    nonum = client.post("/api/consignment/consignors", headers=h, json={"name": "x" + tag(), "vat_registered": True})
    assert nonum.status_code == 400 and "الرقم الضريبي" in nonum.json()["detail"]
    # later: becomes unregistered from the consignment screen
    u = client.put(f"/api/consignment/consignors/{c['id']}", headers=h, json={"vat_registered": False}).json()
    assert u["vat_registered"] is False


# ---------------------------------------------------------------- pricing

def test_percent_model_registered_supplier(client):
    h = login(client)
    c = _consignor(client, h, vat_registered=True, vat_number="310000000000003",
                   default_pricing_model="percent", default_commission_percent=30)
    _, lot = _intake(client, h, c["id"])                           # 115 incl. VAT = 100 net
    assert lot["pricing_model"] == "percent" and lot["supplier_unit_net"] == 70.0
    _sell(client, h, lot, 2)
    st = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()
    t = st["totals"]
    assert t["retail_gross"] == 230.0 and t["retail_net"] == 200.0
    assert t["supplier_net"] == 140.0 and t["supplier_vat"] == 21.0 and t["due"] == 161.0
    assert t["shop_margin"] == 60.0 and t["qty_sold"] == 2
    e = st["entries"][0]
    assert e["type"] == "accrual" and e["document"] and e["qty"] == 2


def test_fixed_model_unregistered_supplier_and_margin_warning(client):
    h = login(client)
    c = _consignor(client, h, default_pricing_model="fixed")
    bad = client.post("/api/consignment/intake", headers=h, json={"consignor_id": c["id"], "lines": [
        {"item_name": "x", "qty": 1, "unit_price": 115}]})
    assert bad.status_code == 400 and "سعر المورّد" in bad.json()["detail"]
    res, lot = _intake(client, h, c["id"], supplier_price=60)
    assert res["warnings"] == [] and lot["supplier_price"] == 60 and lot["supplier_unit_net"] == 60.0
    _sell(client, h, lot, 3)
    t = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()["totals"]
    assert t["supplier_net"] == 180.0 and t["supplier_vat"] == 0 and t["due"] == 180.0
    assert t["shop_margin"] == 120.0                               # 300 net - 180
    res, _ = _intake(client, h, c["id"], supplier_price=100)       # = net price -> no margin
    assert res["warnings"] and "هامش" in res["warnings"][0]


# ---------------------------------------------------------------- customer returns

def test_customer_return_reverses_due_and_restores_lot(client):
    h = login(client)
    c = _consignor(client, h, vat_registered=True, vat_number="310000000000003", default_commission_percent=25)
    _, lot = _intake(client, h, c["id"], qty=3, unit_price=33.33)
    sale = _sell(client, h, lot, 3)
    st0 = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()["totals"]

    def ret(q):
        r = client.post("/api/returns/", headers=h, json={
            "sale_id": sale["id"], "items": [{"product_id": lot["product_id"], "quantity": q}],
            "reason": "تالف", "refund_method": "cash"})
        assert r.status_code == 200, r.text

    ret(1)
    stock = client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()
    assert stock[0]["qty_remaining"] == 1.0
    assert client.get(f"/api/products/{lot['product_id']}", headers=h).json()["stock"] == 0   # not own stock
    st1 = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()
    rev = [e for e in st1["entries"] if e["type"] == "reversal"]
    assert len(rev) == 1 and rev[0]["qty"] == -1 and rev[0]["document"]
    assert st1["totals"]["qty_returned_by_customers"] == 1
    ret(2)
    st2 = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()["totals"]
    # everything returned -> exactly zero, no halala left over
    for k in ("retail_gross", "retail_net", "supplier_net", "supplier_vat", "due"):
        assert st2[k] == 0, (k, st0[k], st2[k])
    assert client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()[0]["qty_remaining"] == 3.0


def test_customer_return_reopens_a_lot_returned_to_supplier(client):
    h = login(client)
    c = _consignor(client, h, default_commission_percent=20)
    _, lot = _intake(client, h, c["id"], qty=2)
    sale = _sell(client, h, lot, 1)
    assert client.post("/api/consignment/return", headers=h,
                       json={"consignment_item_id": lot["id"], "qty": 1}).status_code == 200
    assert client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json() == []
    client.post("/api/returns/", headers=h, json={
        "sale_id": sale["id"], "items": [{"product_id": lot["product_id"], "quantity": 1}],
        "reason": "تبديل", "refund_method": "cash"})
    again = client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()
    assert again and again[0]["qty_remaining"] == 1.0


# ---------------------------------------------------------------- statement + payouts

def test_period_statement_opening_and_closing(client):
    h = login(client)
    c = _consignor(client, h, default_commission_percent=50)
    _, lot = _intake(client, h, c["id"], qty=5, unit_price=23)     # 20 net -> supplier 10 per unit
    _sell(client, h, lot, 2)
    # move that first sale to 40 days ago
    with engine.begin() as cn:
        cn.execute(text("SELECT set_config('app.current_tenant', (SELECT id::text FROM tenants WHERE slug='bayan'), true)"))
        cn.execute(text("UPDATE consignment_ledger SET created_at = created_at - interval '40 days' "
                        "WHERE consignor_id = :c"), {"c": c["id"]})
    _sell(client, h, lot, 1)
    client.post("/api/consignment/payout", headers=h, json={"consignor_id": c["id"], "amount": 5})
    today = date.today()
    st = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h,
                    params={"date_from": (today - timedelta(days=7)).isoformat(),
                            "date_to": (today + timedelta(days=1)).isoformat()}).json()
    assert st["opening_balance"] == 20.0
    assert st["totals"]["due"] == 10.0 and st["totals"]["paid"] == 5.0
    assert st["closing_balance"] == 25.0
    assert [e["type"] for e in st["entries"]] == ["accrual", "payout"]
    row = next(s for s in st["stock"] if s["id"] == lot["id"])
    assert row["sold_in_period"] == 1 and row["qty_remaining"] == 2
    # whole history
    full = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()
    assert full["opening_balance"] == 0 and full["closing_balance"] == 25.0
    bad = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h,
                     params={"date_from": "2026-12-10", "date_to": "2026-12-01"})
    assert bad.status_code == 400


def test_payout_records_supplier_document(client):
    h = login(client)
    reg = _consignor(client, h, vat_registered=True, vat_number="310000000000003")
    r = client.post("/api/consignment/payout", headers=h, json={
        "consignor_id": reg["id"], "amount": 50, "doc_type": "receipt", "doc_number": "R-1"}).json()
    assert r["warning"] and "فاتورة ضريبية" in r["warning"]
    r = client.post("/api/consignment/payout", headers=h, json={
        "consignor_id": reg["id"], "amount": 50, "doc_type": "tax_invoice", "doc_number": "INV-77",
        "doc_date": date.today().isoformat()}).json()
    assert r["warning"] is None
    assert client.post("/api/consignment/payout", headers=h, json={
        "consignor_id": reg["id"], "amount": 1, "doc_type": "nonsense"}).status_code == 400
    st = client.get(f"/api/consignment/consignors/{reg['id']}/statement", headers=h).json()
    pays = [e for e in st["entries"] if e["type"] == "payout"]
    assert pays[-1]["document"] == "INV-77" and pays[-1]["doc_type_label"]


def test_report_shows_supplier_value_of_stock(client):
    h = login(client)
    c = _consignor(client, h, default_pricing_model="fixed")
    _intake(client, h, c["id"], qty=4, unit_price=115, supplier_price=40)
    row = next(r for r in client.get("/api/consignment/report", headers=h).json() if r["consignor_id"] == c["id"])
    assert row["on_hand_value"] == 460.0 and row["on_hand_supplier_value"] == 160.0


def test_no_duplicate_consignors_or_suppliers(client):
    h = login(client)
    name = "زركشات الفن " + tag()
    first = client.post("/api/consignment/consignors", headers=h, json={"name": name})
    assert first.status_code == 200
    for variant in (name, "  " + name.replace(" ", "  ") + " ", name.replace("ا", "أ", 1)):
        r = client.post("/api/consignment/consignors", headers=h, json={"name": variant})
        assert r.status_code == 409 and "يوجد مورّد أمانات" in r.json()["detail"], variant
    # the supplier file created with it can't be duplicated either
    r = client.post("/api/suppliers/", headers=h, json={"name": name})
    assert r.status_code == 409
    # a second consignor can't take an already-linked supplier
    other = client.post("/api/consignment/consignors", headers=h,
                        json={"name": "آخر " + tag(), "supplier_id": first.json()["supplier_id"]})
    assert other.status_code == 409
    # renaming into an existing name is refused
    b = client.post("/api/consignment/consignors", headers=h, json={"name": "ب " + tag()}).json()
    assert client.put(f"/api/consignment/consignors/{b['id']}", headers=h, json={"name": name}).status_code == 409
    # an existing supplier with the same name is linked, not duplicated
    sname = "مورد قائم " + tag()
    sid = client.post("/api/suppliers/", headers=h, json={"name": sname}).json()["id"]
    c = client.post("/api/consignment/consignors", headers=h, json={"name": sname}).json()
    assert c["supplier_id"] == sid
    # an unused duplicate can be deleted; one with goods can't
    assert client.delete(f"/api/consignment/consignors/{b['id']}", headers=h).json()["ok"]
    _, lot = _intake(client, h, c["id"])
    assert client.delete(f"/api/consignment/consignors/{c['id']}", headers=h).status_code == 409
