"""Release 2o — change selling prices of consigned goods (by hand, or from an Odoo export)."""
import io
import json
import secrets

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

import main
from config import settings

PW = settings.bootstrap_admin_password


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def login(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": PW, "tenant": "bayan"})
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _lots(client, h, tag, model="fixed"):
    """Two consignors; lots received by hand. Returns {name: lot}."""
    body = {"name": "مورد أسعار " + tag, "default_pricing_model": model, "default_commission_percent": 30}
    c = client.post("/api/consignment/consignors", headers=h, json=body).json()
    lines = [
        {"item_name": f"سبحة {tag}", "qty": 5, "unit_price": 115, "supplier_price": 60, "barcode": f"77{tag}01"},
        {"item_name": f"مجسم {tag}", "qty": 3, "unit_price": 230, "supplier_price": 150},
    ]
    if model == "percent":
        lines = [{**ln, "supplier_price": None} for ln in lines]
    r = client.post("/api/consignment/intake", headers=h, json={"consignor_id": c["id"], "lines": lines})
    assert r.status_code == 200, r.text
    stock = client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()
    return c, {lot["product_name"]: lot for lot in stock}


def _preview(client, h, data, opts=None):
    files = {"file": ("products.xlsx", data, "application/octet-stream")}
    return client.post("/api/consignment/prices/preview", headers=h, files=files,
                       data={"options": json.dumps(opts or {})})


def test_change_one_lot_by_hand_is_logged_and_sold_at_the_new_price(client):
    h = login(client)
    tag = secrets.token_hex(2)
    c, lots = _lots(client, h, tag)
    lot = lots[f"سبحة {tag}"]
    r = client.put(f"/api/consignment/items/{lot['id']}/price", headers=h,
                   json={"unit_price": 103.5, "note": "تصحيح من أودو"})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] and r.json()["new_price"] == 103.5 and r.json()["lot"]["unit_price"] == 103.5
    # same price again: nothing logged
    assert client.put(f"/api/consignment/items/{lot['id']}/price", headers=h,
                      json={"unit_price": 103.5}).json() == {"changed": False}
    hist = client.get(f"/api/consignment/items/{lot['id']}/price-history", headers=h).json()
    assert len(hist) == 1 and hist[0]["old_price"] == 115 and hist[0]["new_price"] == 103.5
    assert hist[0]["source"] == "manual" and hist[0]["note"] == "تصحيح من أودو"

    sale = client.post("/api/sales/", headers=h, json={"payment_method": "cash", "items": [
        {"product_id": lot["product_id"], "quantity": 1, "consignment_item_id": lot["id"]}]})
    assert sale.status_code == 200, sale.text
    assert float(sale.json()["total"]) == 103.5
    # fixed model: the supplier still gets 60
    st = client.get(f"/api/consignment/consignors/{c['id']}/statement", headers=h).json()
    assert st["closing_balance"] == 60.0

    # no margin left -> applied with a warning
    r = client.put(f"/api/consignment/items/{lot['id']}/price", headers=h, json={"unit_price": 69})
    assert r.status_code == 200 and "هامش" in r.json()["warning"]
    assert client.put(f"/api/consignment/items/{lot['id']}/price", headers=h,
                      json={"unit_price": 0}).status_code == 400


def test_prices_from_an_odoo_export_preview_then_apply(client):
    h = login(client)
    tag = secrets.token_hex(2)
    c, lots = _lots(client, h, tag)
    data = _xlsx([
        ["الاسم", "الباركود", "سعر البيع", "التكلفة", "البائعون/البائع"],
        [f"سبحة {tag}", f"77{tag}01", 90, 55, c["name"]],     # by barcode; 90 + VAT = 103.50
        [f"مجسم {tag}", None, 200, 150, c["name"]],           # by name; 230 -> 230 (unchanged)
        [f"غير موجود {tag}", None, 50, 10, None],
    ])
    r = _preview(client, h, data, {"update_supplier_price": True})
    assert r.status_code == 200, r.text
    pv = r.json()
    mine = [x for x in pv["changes"] if x["lot_id"] in {l["id"] for l in lots.values()}]
    assert len(mine) == 1
    ch = mine[0]
    assert ch["old_price"] == 115 and ch["new_price"] == 103.5 and ch["new_supplier_price"] == 55
    assert ch["change_pct"] == -10.0
    assert any(x["name"] == f"غير موجود {tag}" for x in pv["not_found"])
    # nothing written by the preview
    assert client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()[0]["unit_price"] in (115, 230)

    r = client.post("/api/consignment/prices/commit", headers=h, json={
        "rows": pv["rows"], "update_supplier_price": True, "lot_ids": [ch["lot_id"]]})
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 1
    stock = {l["product_name"]: l for l in client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()}
    assert stock[f"سبحة {tag}"]["unit_price"] == 103.5 and stock[f"سبحة {tag}"]["supplier_price"] == 55
    assert stock[f"مجسم {tag}"]["unit_price"] == 230
    hist = client.get(f"/api/consignment/items/{ch['lot_id']}/price-history", headers=h).json()
    assert hist[0]["source"] == "odoo"


def test_percent_lots_and_vat_hint(client):
    h = login(client)
    tag = secrets.token_hex(2)
    c, lots = _lots(client, h, tag, model="percent")
    # the file's prices already include VAT, but the option says they don't -> +15% hint
    rows = [["Name", "Barcode", "Sales Price"]]
    for i in range(3):
        rows.append([f"عنصر {tag} {i}", None, 100])
    rows.append([f"سبحة {tag}", f"77{tag}01", 115])
    rows.append([f"مجسم {tag}", None, 230])
    # three extra lots so the hint has enough rows
    for i in range(3):
        client.post("/api/consignment/intake", headers=h, json={"consignor_id": c["id"], "lines": [
            {"item_name": f"عنصر {tag} {i}", "qty": 1, "unit_price": 100}]})
    pv = _preview(client, h, _xlsx(rows)).json()
    mine = [x for x in pv["changes"] if tag in x["name"]]
    assert len(mine) == 5 and all(x["model"] == "percent" and x["new_supplier_price"] is None for x in mine)
    assert pv["vat_hint"] and "شاملة الضريبة" in pv["vat_hint"]
    pv2 = _preview(client, h, _xlsx(rows), {"price_includes_vat": True}).json()
    assert not [x for x in pv2["changes"] if tag in x["name"]]       # all equal now


def test_sold_out_or_returned_lots_cannot_be_repriced(client):
    h = login(client)
    tag = secrets.token_hex(2)
    c, lots = _lots(client, h, tag)
    lot = lots[f"مجسم {tag}"]
    client.post("/api/consignment/return", headers=h, json={"consignment_item_id": lot["id"], "qty": 3})
    r = client.put(f"/api/consignment/items/{lot['id']}/price", headers=h, json={"unit_price": 200})
    assert r.status_code == 400
