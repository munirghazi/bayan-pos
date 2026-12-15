"""Release 2n — reports centre: cost snapshot on invoice lines, report permissions per
category, the phase 1 reports, Excel/PDF exports and scheduled e-mails."""
import io
import secrets
from datetime import datetime, timedelta, timezone, date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import main
from config import settings
from database import engine
from tests.test_permissions import make, PW

ADMIN_PW = settings.bootstrap_admin_password


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def login(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW, "tenant": "bayan"})
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def tag():
    return secrets.token_hex(3)


def _category(client, h):
    r = client.post("/api/products/categories", headers=h, json={"name": "فئة " + tag()})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _product(client, h, cat, price, cost, stock):
    r = client.post("/api/products/", headers=h, json={
        "name": "صنف " + tag(), "price": price, "cost_price": cost, "stock": stock, "category_id": cat})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _sell(client, h, items):
    r = client.post("/api/sales/", headers=h, json={"items": items, "payment_method": "cash"})
    assert r.status_code == 200, r.text
    return r.json()


def _consigned_lot(client, h, **line):
    c = client.post("/api/consignment/consignors", headers=h, json={"name": "مورّد " + tag()}).json()
    line = {"item_name": "أمانة " + tag(), "qty": 5, "unit_price": 115, "pricing_model": "fixed",
            "supplier_price": 60, **line}
    r = client.post("/api/consignment/intake", headers=h, json={"consignor_id": c["id"], "lines": [line]})
    assert r.status_code == 200, r.text
    lot = client.get(f"/api/consignment/stock?consignor_id={c['id']}", headers=h).json()[0]
    return c, lot


def _run(client, h, key, **params):
    r = client.get(f"/api/reports/center/run/{key}", headers=h, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _today():
    from reports_center import today
    return today().isoformat()


# ---------------------------------------------------------------- cost snapshot

def test_invoice_and_credit_note_lines_keep_their_cost(client):
    h = login(client)
    cat = _category(client, h)
    pid = _product(client, h, cat, price=115, cost=40, stock=10)
    sale = _sell(client, h, [{"product_id": pid, "quantity": 3}])
    c, lot = _consigned_lot(client, h)
    sale2 = _sell(client, h, [{"product_id": lot["product_id"], "quantity": 2, "consignment_item_id": lot["id"]}])
    with engine.connect() as cx:
        cx.execute(text("SELECT set_config('app.current_tenant', (SELECT id FROM tenants WHERE slug='bayan')::text, false)"))
        assert float(cx.execute(text("SELECT line_cost FROM sale_items WHERE sale_id=:s"), {"s": sale["id"]}).scalar()) == 120.0
        assert float(cx.execute(text("SELECT line_cost FROM sale_items WHERE sale_id=:s"), {"s": sale2["id"]}).scalar()) == 120.0
    r = client.post("/api/returns/", headers=h, json={"sale_id": sale["id"], "reason": "تالف",
                                                      "items": [{"product_id": pid, "quantity": 1}]})
    assert r.status_code == 200, r.text
    r2 = client.post("/api/returns/", headers=h, json={"sale_id": sale2["id"], "reason": "تغيير",
                                                       "items": [{"product_id": lot["product_id"], "quantity": 1}]})
    assert r2.status_code == 200, r2.text
    with engine.connect() as cx:
        cx.execute(text("SELECT set_config('app.current_tenant', (SELECT id FROM tenants WHERE slug='bayan')::text, false)"))
        assert float(cx.execute(text("SELECT line_cost FROM return_items WHERE return_id=:r"), {"r": r.json()["id"]}).scalar()) == 40.0
        assert float(cx.execute(text("SELECT line_cost FROM return_items WHERE return_id=:r"), {"r": r2.json()["id"]}).scalar()) == 60.0


# ---------------------------------------------------------------- permissions

def test_each_report_category_has_its_own_permission(client):
    h = login(client)
    _u, hs = make(client, h, "custom", ["reports_sales"])
    cat = client.get("/api/reports/center/catalog", headers=hs).json()
    assert [c["key"] for c in cat["categories"]] == ["sales"] and cat["can_cost"] is False
    assert client.get("/api/reports/center/run/sales_by_item", headers=hs).status_code == 200
    assert client.get("/api/reports/center/run/gross_profit", headers=hs).status_code == 403
    assert client.get("/api/reports/center/run/stock_valuation", headers=hs).status_code == 403
    # without the finance permission: no cost or margin columns
    cols = {c["key"] for c in _run(client, hs, "sales_by_item")["sections"][0]["columns"]}
    assert "cost" not in cols and "margin" not in cols
    cols = {c["key"] for c in _run(client, h, "sales_by_item")["sections"][0]["columns"]}
    assert {"cost", "margin", "margin_pct"} <= cols

    _u, hn = make(client, h, "custom", ["sell"])
    assert client.get("/api/reports/center/catalog", headers=hn).status_code == 403
    _u, hf = make(client, h, "custom", ["reports_finance"])
    assert [c["key"] for c in client.get("/api/reports/center/catalog", headers=hf).json()["categories"]] == ["finance"]

    perms = {p["key"]: p for p in client.get("/api/auth/permissions", headers=h).json()["permissions"]}
    assert {perms[k]["group"] for k in ("reports_sales", "reports_inventory", "reports_finance")} == {"التقارير"}


# ---------------------------------------------------------------- reports

def test_sales_by_item_and_category_are_net_of_returns(client):
    h = login(client)
    cat = _category(client, h)
    a = _product(client, h, cat, price=115, cost=50, stock=20)      # net 100 each
    b = _product(client, h, cat, price=230, cost=120, stock=20)     # net 200 each
    s = _sell(client, h, [{"product_id": a, "quantity": 4}, {"product_id": b, "quantity": 1}])
    client.post("/api/returns/", headers=h, json={"sale_id": s["id"], "reason": "x",
                                                  "items": [{"product_id": a, "quantity": 1}]})
    rep = _run(client, h, "sales_by_item", category_id=cat, date_from=_today(), date_to=_today())
    rows = {r["name"]: r for r in rep["sections"][0]["rows"]}
    ra = next(r for r in rows.values() if r["qty_sold"] == 4)
    assert ra["qty_returned"] == 1 and ra["net_qty"] == 3 and ra["net"] == 300.0
    assert ra["cost"] == 150.0 and ra["margin"] == 150.0 and ra["margin_pct"] == 50.0
    t = rep["sections"][0]["totals"]
    assert t["net"] == 500.0 and t["cost"] == 270.0 and t["margin"] == 230.0 and t["vat"] == 75.0
    assert round(sum(r["share"] for r in rows.values()), 1) == 100.0

    by_cat = _run(client, h, "sales_by_category", date_from=_today(), date_to=_today())
    row = next(r for r in by_cat["sections"][0]["rows"] if r["name"].startswith("فئة ") and r["net"] == 500.0)
    assert row["products"] == 2 and row["margin"] == 230.0


def test_top_bottom_lists_unsold_stock(client):
    h = login(client)
    cat = _category(client, h)
    hot = _product(client, h, cat, price=10, cost=5, stock=50)
    cold = _product(client, h, cat, price=10, cost=5, stock=7)
    _sell(client, h, [{"product_id": hot, "quantity": 5}])
    rep = _run(client, h, "top_bottom", category_id=cat, metric="qty", limit=5)
    top, bottom = rep["sections"]
    assert top["rows"][0]["qty"] == 5 and top["rows"][0]["remaining"] == 45
    assert bottom["rows"][0]["qty"] == 0 and bottom["rows"][0]["remaining"] == 7
    assert bottom["rows"][0]["last_sale"] == "لم يُبع"


def test_stock_valuation_separates_owned_and_consignment(client):
    h = login(client)
    cat = _category(client, h)
    _product(client, h, cat, price=115, cost=30, stock=4)
    rep = _run(client, h, "stock_valuation", category_id=cat, kind="owned")
    row = rep["sections"][0]["rows"][0]
    assert row["kind"] == "owned" and row["qty"] == 4 and row["cost"] == 120.0 and row["sale"] == 400.0
    c, lot = _consigned_lot(client, h, qty=3)
    rep = _run(client, h, "stock_valuation", consignor_id=c["id"])
    row = rep["sections"][0]["rows"][0]
    assert row["kind"] == "consignment" and row["qty"] == 3 and row["cost"] == 180.0 and row["sale"] == 300.0
    # yesterday: the owned product did not exist yet
    y = (date.fromisoformat(_today()) - timedelta(days=1)).isoformat()
    assert _run(client, h, "stock_valuation", category_id=cat, kind="owned", as_of=y)["sections"][0]["rows"] == []


def test_consignment_sell_through_and_payables(client):
    h = login(client)
    c, lot = _consigned_lot(client, h, qty=10)                    # fixed 60 / unit, supplier not VAT-registered
    _sell(client, h, [{"product_id": lot["product_id"], "quantity": 4, "consignment_item_id": lot["id"]}])
    st = _run(client, h, "consignment_sell_through", consignor_id=c["id"])["sections"][0]["rows"][0]
    assert st["received"] == 10 and st["sold"] == 4 and st["remaining"] == 6 and st["sell_through"] == 40.0
    r = client.post("/api/consignment/payout", headers=h, json={"consignor_id": c["id"], "amount": 100,
                                                                 "doc_type": "receipt", "doc_number": "R-1"})
    assert r.status_code == 200, r.text
    pay = _run(client, h, "consignor_payables", consignor_id=c["id"], date_from=_today(), date_to=_today())
    row = pay["sections"][0]["rows"][0]
    assert row["opening"] == 0 and row["due"] == 240.0 and row["paid"] == 100.0 and row["closing"] == 140.0
    assert row["doc"] == "سند قبض"

    prof = _run(client, h, "profit_by_supplier", consignor_id=c["id"], date_from=_today(), date_to=_today())
    row = prof["sections"][0]["rows"][0]
    assert row["net"] == 400.0 and row["cost"] == 240.0 and row["margin"] == 160.0 and row["margin_pct"] == 40.0

    gp = _run(client, h, "gross_profit", consignor_id=c["id"], date_from=_today(), date_to=_today())
    lines = {r["item"].strip(): r for r in gp["sections"][0]["rows"]}
    assert lines["مجمل الربح"]["current"] >= 160.0


def test_previous_period_rules():
    from reports_center import _previous_period
    assert _previous_period(date(2026, 11, 1), date(2026, 11, 30)) == (date(2026, 10, 1), date(2026, 10, 31))
    assert _previous_period(date(2026, 11, 10), date(2026, 11, 16)) == (date(2026, 11, 3), date(2026, 11, 9))


def test_bad_parameters_are_refused(client):
    h = login(client)
    assert client.get("/api/reports/center/run/nope", headers=h).status_code == 404
    assert client.get("/api/reports/center/run/sales_by_item", headers=h,
                      params={"date_from": "2026-11-10", "date_to": "2026-11-01"}).status_code == 400
    assert client.get("/api/reports/center/run/sales_by_item", headers=h,
                      params={"kind": "bad"}).status_code == 400


# ---------------------------------------------------------------- exports

def test_excel_and_pdf_exports(client):
    h = login(client)
    r = client.get("/api/reports/center/export/sales_by_item", headers=h, params={"format": "xlsx"})
    assert r.status_code == 200 and r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.sheet_view.rightToLeft is True
    texts = [c.value for row in ws.iter_rows(max_row=8) for c in row if c.value]
    assert any("المبيعات حسب الصنف" in str(t) for t in texts)
    r = client.get("/api/reports/center/export/stock_valuation", headers=h, params={"format": "pdf"})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert "filename*=UTF-8''" in r.headers["content-disposition"]
    assert client.get("/api/reports/center/export/sales_by_item", headers=h,
                      params={"format": "doc"}).status_code == 400


# ---------------------------------------------------------------- schedules

def test_period_dates_and_next_run():
    import report_schedules as rs
    d = date(2026, 12, 3)                                           # Thursday
    assert rs.period_dates("yesterday", d) == (date(2026, 12, 2),) * 2
    assert rs.period_dates("last_month", d) == (date(2026, 11, 1), date(2026, 11, 30))
    assert rs.period_dates("last_week", d) == (date(2026, 11, 21), date(2026, 11, 27))   # Sat … Fri
    assert rs.period_dates("month_to_date", d) == (date(2026, 12, 1), d)

    class S:
        frequency, weekday, month_day, send_hour = "daily", None, None, 7
    after = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)        # 09:00 Riyadh
    assert rs.next_run(S, after) == datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc)
    S.frequency, S.weekday = "weekly", 6                            # Sunday
    assert rs.next_run(S, after) == datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
    S.frequency, S.month_day = "monthly", 1
    assert rs.next_run(S, after) == datetime(2027, 1, 1, 4, 0, tzinfo=timezone.utc)


def test_schedule_crud_and_runner(client, monkeypatch):
    import mailer
    import report_schedules as rs
    h = login(client)
    body = {"report_key": "gross_profit", "frequency": "weekly", "weekday": 6, "send_hour": 8,
            "period": "last_week", "formats": "both", "recipients": ["Fin@Example.com", "fin@example.com"]}
    r = client.post("/api/reports/center/schedules", headers=h, json=body)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["recipients"] == ["fin@example.com"] and s["name"] == "ملخص مجمل الربح" and s["next_run_at"]
    assert client.post("/api/reports/center/schedules", headers=h,
                       json={**body, "recipients": ["not-an-email"]}).status_code == 400
    assert client.post("/api/reports/center/schedules", headers=h,
                       json={**body, "frequency": "weekly", "weekday": None}).status_code == 400

    # a user without the finance permission cannot schedule or see a finance report
    _u, hs = make(client, h, "custom", ["reports_sales"])
    assert client.post("/api/reports/center/schedules", headers=hs, json=body).status_code == 403
    assert all(x["id"] != s["id"] for x in client.get("/api/reports/center/schedules", headers=hs).json())

    sent = []
    monkeypatch.setattr(mailer, "enabled", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body, attachments=(), sender_name=None:
                        sent.append((to, subject, [a[0] for a in attachments], [a[1][:4] for a in attachments])))
    r = client.post(f"/api/reports/center/schedules/{s['id']}/send-now", headers=h)
    assert r.status_code == 200, r.text
    to, subject, names, heads = sent[-1]
    assert to == ["fin@example.com"] and "ملخص مجمل الربح" in subject
    assert names[0].endswith(".pdf") and names[1].endswith(".xlsx") and heads[0] == b"%PDF"
    after = client.get("/api/reports/center/schedules", headers=h).json()
    row = next(x for x in after if x["id"] == s["id"])
    assert row["last_status"] == "sent" and row["next_run_at"] == s["next_run_at"]   # manual send keeps the plan

    # the runner sends what is due and moves next_run_at forward
    from database import SessionLocal, ReportSchedule
    db = SessionLocal()
    try:
        tid = db.execute(text("SELECT id FROM tenants WHERE slug='bayan'")).scalar()
        pin = lambda: db.execute(text("SELECT set_config('app.current_tenant', :t, false)"), {"t": str(tid)})  # noqa: E731
        pin()
        db.execute(text("UPDATE report_schedules SET next_run_at = now() - interval '1 minute' WHERE id=:i"),
                   {"i": s["id"]})
        db.commit()
        pin()
        res = rs.run_due(db, repin=pin)
        assert any(x["id"] == s["id"] and x["sent"] for x in res)
        pin()
        row = db.query(ReportSchedule).filter(ReportSchedule.id == s["id"]).first()
        assert row.next_run_at > datetime.now(timezone.utc)
    finally:
        db.close()

    # creator loses the permission → the schedule is skipped and switched off
    u, hc = make(client, h, "custom", ["reports_finance"])
    s2 = client.post("/api/reports/center/schedules", headers=hc, json=body).json()
    client.put(f"/api/auth/users/{u['id']}", headers=h, json={"permissions": ["sell"], "role": "custom"})
    r = client.post(f"/api/reports/center/schedules/{s2['id']}/send-now", headers=h)
    assert r.status_code == 502 and "صلاحية" in r.json()["detail"]
    row = next(x for x in client.get("/api/reports/center/schedules", headers=h).json() if x["id"] == s2["id"])
    assert row["is_active"] is False and row["last_status"] == "skipped"

    assert client.delete(f"/api/reports/center/schedules/{s['id']}", headers=h).json()["deleted"] is True


def test_dashboard_sales_are_net_of_returns(client):
    h = login(client)
    before = client.get("/api/reports/dashboard", headers=h).json()
    cat = _category(client, h)
    pid = _product(client, h, cat, price=115, cost=50, stock=5)
    s = _sell(client, h, [{"product_id": pid, "quantity": 2}])                  # 230.00
    r = client.post("/api/returns/", headers=h, json={"sale_id": s["id"], "reason": "x",
                                                      "items": [{"product_id": pid, "quantity": 1}]})
    assert r.status_code == 200, r.text
    after = client.get("/api/reports/dashboard", headers=h).json()
    for k in ("today", "all_time"):
        assert round(after[k]["sales_total"] - before[k]["sales_total"], 2) == 115.0      # 230 − 115
        assert round(after[k]["sales_gross"] - before[k]["sales_gross"], 2) == 230.0
        assert after[k]["returns_count"] - before[k]["returns_count"] == 1
    top = after["recent_documents"][0]
    assert top["kind"] == "return" and top["total"] == -115.0
