"""Release 2m — import consignment goods from an Odoo product export (XLSX / CSV)."""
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


def _odoo_export(tag, v1, v2):
    """Arabic Odoo 17 export: 2nd vendor of a product on an extra row with an empty name."""
    return _xlsx([
        ["الاسم", "المرجع الداخلي", "الباركود", "سعر البيع", "التكلفة", "الكمية في اليد", "فئة المنتج",
         "البائعون/البائع", "البائعون/السعر"],
        [f"عطر عود {tag}", "OUD-50", f"628{tag}0001", 200, 90, 10, "عطور", v1, 95],
        [None, None, None, None, None, None, None, "مورد آخر", 80],          # 2nd vendor -> ignored
        [f"بخور ملكي {tag}", "BKH-1", f"628{tag}0002", 60, 25, 6, "بخور", v1, 27],
        [f"سجادة {tag}", None, None, 150, 95, 5, "مفروشات", v2, 100],
        [f"صنف بلا كمية {tag}", None, None, 30, 10, 0, None, v2, None],
        [f"صنف بلا مورد {tag}", None, None, 30, 10, 2, None, None, None],
    ])


def _preview(client, h, data, name="products.xlsx", mapping=None):
    files = {"file": (name, data, "application/octet-stream")}
    form = {"mapping": json.dumps(mapping)} if mapping else None
    return client.post("/api/consignment/import/preview", headers=h, files=files, data=form)


def test_preview_detects_columns_and_folds_extra_vendor_rows(client):
    h = login(client)
    tag = secrets.token_hex(2)
    p = _preview(client, h, _odoo_export(tag, "لولوة " + tag, "سوزان " + tag))
    assert p.status_code == 200, p.text
    d = p.json()
    assert set(d["mapping"]) >= {"name", "ref", "barcode", "price", "cost", "qty", "vendor", "vendor_price"}
    assert len(d["rows"]) == 5                                     # extra vendor row folded
    first = d["rows"][0]
    assert first["vendor"] == "لولوة " + tag and first["vendor_price"] == 95 and first["barcode"] == f"628{tag}0001"
    assert {v["name"] for v in d["vendors"]} == {"لولوة " + tag, "سوزان " + tag}
    assert all(v["consignor_id"] is None for v in d["vendors"]) and d["rows_without_vendor"] == 1


def test_commit_creates_vendors_lots_and_prices(client):
    h = login(client)
    tag = secrets.token_hex(2)
    v1, v2 = "لولوة " + tag, "سوزان " + tag
    # v2 already exists as a fixed-price consignor
    fixed = client.post("/api/consignment/consignors", headers=h,
                        json={"name": v2, "default_pricing_model": "fixed"}).json()
    rows = _preview(client, h, _odoo_export(tag, v1, v2)).json()["rows"]
    r = client.post("/api/consignment/import/commit", headers=h, json={
        "rows": rows, "price_includes_vat": False, "create_missing_vendors": True,
        "new_vendor_model": "percent", "new_vendor_commission": 30, "supplier_price_source": "vendor_price"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["imported"] == 3 and out["created_vendors"] == [v1] and out["intakes"] == 2
    assert {s["name"] for s in out["skipped"]} == {f"صنف بلا كمية {tag}", f"صنف بلا مورد {tag}"}
    cons = {c["name"]: c for c in client.get("/api/consignment/consignors", headers=h).json()}
    assert cons[v1]["default_pricing_model"] == "percent" and cons[v1]["default_commission_percent"] == 30
    lots = {l["product_name"]: l for l in client.get(f"/api/consignment/stock?consignor_id={cons[v1]['id']}",
                                                     headers=h).json()}
    oud = lots[f"عطر عود {tag}"]
    assert oud["unit_price"] == 230.0 and oud["qty_remaining"] == 10 and oud["barcode"] == f"628{tag}0001"
    assert oud["pricing_model"] == "percent" and oud["commission_percent"] == 30
    rug = client.get(f"/api/consignment/stock?consignor_id={fixed['id']}", headers=h).json()[0]
    assert rug["pricing_model"] == "fixed" and rug["supplier_price"] == 100 and rug["barcode"].startswith("CN")
    # scanning the Odoo barcode at the POS finds the lot
    assert client.get(f"/api/consignment/lookup?code=628{tag}0001", headers=h).json()["id"] == oud["id"]
    # importing the same file again: the barcodes are taken -> those rows are skipped
    again = client.post("/api/consignment/import/commit", headers=h, json={
        "rows": rows, "create_missing_vendors": True, "supplier_price_source": "vendor_price"}).json()
    assert any("مستخدم" in "".join(s["problems"]) for s in again["skipped"])


def test_strict_mode_reports_the_first_bad_line(client):
    h = login(client)
    tag = secrets.token_hex(2)
    rows = _preview(client, h, _odoo_export(tag, "x" + tag, "y" + tag)).json()["rows"]
    r = client.post("/api/consignment/import/commit", headers=h, json={"rows": rows, "skip_invalid": False})
    assert r.status_code == 400 and "السطر 2" in r.json()["detail"] and "بلا مورّد" in r.json()["detail"]


def test_csv_english_headers_default_vendor_and_vat_inclusive(client):
    h = login(client)
    tag = secrets.token_hex(2)
    con = client.post("/api/consignment/consignors", headers=h,
                      json={"name": "افتراضي " + tag, "default_commission_percent": 20}).json()
    csv_ = ("Name,Internal Reference,Barcode,Sales Price,Quantity On Hand\n"
            f"Tasbih {tag},T-1,,115.00,4\n").encode("utf-8-sig")
    d = _preview(client, h, csv_, "export.csv").json()
    assert d["mapping"]["price"] == 3 and d["rows"][0]["qty"] == 4
    out = client.post("/api/consignment/import/commit", headers=h, json={
        "rows": d["rows"], "price_includes_vat": True, "default_consignor_id": con["id"]}).json()
    assert out["imported"] == 1
    lot = client.get(f"/api/consignment/stock?consignor_id={con['id']}", headers=h).json()[0]
    assert lot["unit_price"] == 115.0 and lot["commission_percent"] == 20


def test_manual_mapping_and_bad_files(client):
    h = login(client)
    data = _xlsx([["A", "B", "C"], ["منتج", 50, 3]])
    assert _preview(client, h, data).status_code == 400            # no name column found
    d = _preview(client, h, data, mapping={"name": 0, "price": 1, "qty": 2}).json()
    assert d["rows"][0]["price"] == 50 and d["rows"][0]["qty"] == 3
    assert _preview(client, h, b"%PDF-1.4", "x.pdf").status_code == 400


def test_file_vendor_can_be_mapped_to_an_existing_consignor(client):
    h = login(client)
    tag = secrets.token_hex(2)
    con = client.post("/api/consignment/consignors", headers=h,
                      json={"name": "زركشات الفن " + tag, "default_commission_percent": 25}).json()
    data = _xlsx([["Name", "Sales Price", "Quantity On Hand", "Vendors/Vendor"],
                  [f"شال {tag}", 100, 2, "زركشات"]])                 # Odoo spells it differently
    rows = _preview(client, h, data).json()["rows"]
    out = client.post("/api/consignment/import/commit", headers=h, json={
        "rows": rows, "vendor_map": {"زركشات": con["id"]}, "create_missing_vendors": True}).json()
    assert out["imported"] == 1 and out["created_vendors"] == []
    assert client.get(f"/api/consignment/stock?consignor_id={con['id']}", headers=h).json()[0]["commission_percent"] == 25
    # the Odoo spelling is remembered: the next import matches without mapping
    c = next(x for x in client.get("/api/consignment/consignors", headers=h).json() if x["id"] == con["id"])
    assert c["odoo_name"] == "زركشات"
    data2 = _xlsx([["Name", "Sales Price", "Quantity On Hand", "Vendors/Vendor"], [f"وشاح {tag}", 80, 1, "زركشات"]])
    pv = _preview(client, h, data2).json()
    assert pv["vendors"][0]["consignor_id"] == con["id"] and pv["vendors"][0]["consignor_name"] == con["name"]
    out = client.post("/api/consignment/import/commit", headers=h, json={"rows": pv["rows"]}).json()
    assert out["imported"] == 1
    # and can be edited on the consignor
    u = client.put(f"/api/consignment/consignors/{con['id']}", headers=h, json={"odoo_name": "  Zarkashat  "}).json()
    assert u["odoo_name"] == "Zarkashat"


def test_grouped_export_with_vendor_in_category(client):
    """Bayinat's real export: grouped by category, «منتجات تحت التصريف - <vendor>», no vendor column."""
    h = login(client)
    tag = secrets.token_hex(2)
    cat = f"منتجات تحت التصريف - زركشات {tag}"
    data = _xlsx([
        ["Name", "Internal Reference", "Barcode", "Sales Price", "Cost", "Product Category", "Quantity On Hand",
         "Unit of Measure"],
        [f"{cat} (2)", None, None, 28, 20, None, 70, None],                  # group subtotal row
        [f"ستاند {tag}", None, f"0624{tag}921", 14, 10, cat, 50, "Units"],
        [f"صندوق {tag}", None, f"0624{tag}011", 14, 10, cat, 20, "Units"],
    ])
    d = _preview(client, h, data).json()
    assert d["vendor_from_category"] is True and d["skipped_group_rows"] == 1 and len(d["rows"]) == 2
    assert d["rows"][0]["vendor"] == f"زركشات {tag}" and d["rows"][0]["barcode"] == f"0624{tag}921"
    out = client.post("/api/consignment/import/commit", headers=h, json={
        "rows": d["rows"], "price_includes_vat": True, "create_missing_vendors": True,
        "new_vendor_model": "fixed", "supplier_price_source": "cost"}).json()
    assert out["imported"] == 2
    lot = client.get(f"/api/consignment/lookup?code=0624{tag}921", headers=h).json()
    assert lot["unit_price"] == 14.0 and lot["pricing_model"] == "fixed" and lot["supplier_price"] == 10
