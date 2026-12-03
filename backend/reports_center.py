"""Reports centre (release 2n): sales, inventory and finance reports.

Every report returns the same shape, so the screen, the Excel/PDF exports and the
scheduled e-mails all render it the same way:

    {"key", "code", "category", "title", "period", "generated_at",
     "summary": [{"label", "value", "type"}],
     "sections": [{"title", "columns": [{"key", "label", "type"}], "rows": [...], "totals": {...}}],
     "notes": [...]}

Column types: text | int | qty | money | percent | date.

Figures
* Days are Riyadh calendar days; documents are dated by their issue time.
* Sales are net of credit notes: a return counts in the period it was issued in.
* Amounts are before VAT unless the column says otherwise.
* Cost: the cost stored on the invoice line at issue (owned goods: moving-average cost;
  consigned goods: the supplier's due before VAT). A consigned line from before release 2n
  takes its cost from the consignment ledger; an owned line without a stored cost uses
  today's cost and is flagged as estimated.
* Cost and margin columns need the finance permission.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text

import consignment_calc as cc
import invoicing as inv
import perms

KSA = ZoneInfo("Asia/Riyadh")

CATEGORIES = {
    "sales": ("المبيعات", "reports_sales"),
    "inventory": ("المخزون", "reports_inventory"),
    "finance": ("المالية", "reports_finance"),
}

KIND_LABELS = {"owned": "مملوك", "consignment": "أمانة"}
PRICING_LABELS = {cc.PERCENT: "نسبة", cc.FIXED: "سعر ثابت"}

_LOCAL_DATE = ("((cl.created_at AT TIME ZONE current_setting('TimeZone')) "
               "AT TIME ZONE 'Asia/Riyadh')::date")


# ===================================================================== helpers

def today() -> date:
    return datetime.now(KSA).date()


def _day(s: str | None, label: str) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"تاريخ {label} غير صحيح")


def _bounds(d_from: date, d_to: date):
    lo = datetime(d_from.year, d_from.month, d_from.day, tzinfo=KSA).astimezone(timezone.utc)
    hi = (datetime(d_to.year, d_to.month, d_to.day, tzinfo=KSA) + timedelta(days=1)).astimezone(timezone.utc)
    return lo, hi


def _int(v):
    if v in (None, "", "all"):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="قيمة غير صحيحة في عوامل التصفية")


def parse_params(raw: dict) -> dict:
    """Normalise query parameters (strings) into a params dict."""
    t = today()
    d_from = _day(raw.get("date_from"), "البداية") or t.replace(day=1)
    d_to = _day(raw.get("date_to"), "النهاية") or t
    if d_to < d_from:
        raise HTTPException(status_code=400, detail="تاريخ النهاية قبل تاريخ البداية")
    if (d_to - d_from).days > 400:
        raise HTTPException(status_code=400, detail="أقصى مدة للتقرير 400 يوم")
    kind = raw.get("kind") or "all"
    if kind not in ("all", "owned", "consignment"):
        raise HTTPException(status_code=400, detail="نوع البضاعة غير صحيح")
    metric = raw.get("metric") or "value"
    if metric not in ("value", "qty"):
        raise HTTPException(status_code=400, detail="أساس الترتيب غير صحيح")
    limit = _int(raw.get("limit")) or 10
    return {
        "date_from": d_from, "date_to": d_to,
        "as_of": _day(raw.get("as_of"), "الرصيد") or t,
        "location_id": _int(raw.get("location_id")),
        "category_id": _int(raw.get("category_id")),
        "consignor_id": _int(raw.get("consignor_id")),
        "kind": kind, "metric": metric, "limit": max(1, min(limit, 100)),
    }


def ltr(v) -> str:
    """Isolate a date / number inside Arabic text so its digits keep their order."""
    return f"\u2066{v}\u2069"


def _period_label(p) -> str:
    if p["date_from"] == p["date_to"]:
        return f"يوم {ltr(p['date_from'].isoformat())}"
    return f"من {ltr(p['date_from'].isoformat())} إلى {ltr(p['date_to'].isoformat())}"


def _r2(x) -> float:
    return float(round(float(x or 0), 2))


def _pct(part, whole):
    whole = float(whole or 0)
    return round(float(part or 0) * 100 / whole, 1) if whole else None


def _names(db, table: str) -> dict:
    return {r[0]: r[1] for r in db.execute(text(f"SELECT id, name FROM {table}")).all()}


def _vat(db) -> tuple[bool, float]:
    s = inv.seller_snapshot(db)
    return bool(s["vat_registered"]), float(s["vat_rate"] or 0)


def _col(key, label, type_="text"):
    return {"key": key, "label": label, "type": type_}


def _filter_label(db, p, *, period=True, as_of=False) -> list[str]:
    out = []
    if period:
        out.append(_period_label(p))
    if as_of:
        out.append(f"الرصيد في {ltr(p['as_of'].isoformat())}")
    if p.get("location_id"):
        out.append("الفرع: " + str(_names(db, "locations").get(p["location_id"], p["location_id"])))
    if p.get("category_id"):
        out.append("الفئة: " + str(_names(db, "categories").get(p["category_id"], p["category_id"])))
    if p.get("consignor_id"):
        out.append("المورّد: " + str(_names(db, "consignors").get(p["consignor_id"], p["consignor_id"])))
    if p.get("kind") in KIND_LABELS:
        out.append("البضاعة: " + KIND_LABELS[p["kind"]])
    return out


# ===================================================================== sales facts

_FACTS_SQL = """
SELECT 'sale' AS src, s.issued_at, si.product_id, COALESCE(si.product_name, p.name) AS name,
       p.category_id, si.consignment_item_id, ci.consignor_id, p.default_supplier_id,
       si.quantity AS qty, si.line_total - si.line_vat AS net, si.line_vat AS vat,
       si.line_cost AS cost, cl.supplier_net AS ledger_cost, cl.supplier_vat AS supplier_vat,
       p.cost_price
FROM sale_items si
JOIN sales s ON s.id = si.sale_id
JOIN products p ON p.id = si.product_id
LEFT JOIN consignment_items ci ON ci.id = si.consignment_item_id
LEFT JOIN LATERAL (
    SELECT SUM(supplier_net) AS supplier_net, SUM(supplier_vat) AS supplier_vat
    FROM consignment_ledger x
    WHERE x.entry_type = 'accrual' AND x.sale_id = s.id
      AND x.consignment_item_id = si.consignment_item_id) cl ON si.consignment_item_id IS NOT NULL
WHERE s.issued_at >= :lo AND s.issued_at < :hi {loc_s}
UNION ALL
SELECT 'return', r.issued_at, ri.product_id, COALESCE(ri.product_name, p.name),
       p.category_id, ri.consignment_item_id, ci.consignor_id, p.default_supplier_id,
       -ri.quantity, -(ri.line_total - ri.line_vat), -ri.line_vat,
       -ri.line_cost, cl.supplier_net, cl.supplier_vat,
       p.cost_price
FROM return_items ri
JOIN returns r ON r.id = ri.return_id
JOIN products p ON p.id = ri.product_id
LEFT JOIN consignment_items ci ON ci.id = ri.consignment_item_id
LEFT JOIN LATERAL (
    SELECT SUM(supplier_net) AS supplier_net, SUM(supplier_vat) AS supplier_vat
    FROM consignment_ledger x
    WHERE x.entry_type = 'reversal' AND x.return_id = r.id
      AND x.consignment_item_id = ri.consignment_item_id) cl ON ri.consignment_item_id IS NOT NULL
WHERE r.issued_at >= :lo AND r.issued_at < :hi {loc_r}
"""


def sales_facts(db, d_from: date, d_to: date, p: dict) -> list[dict]:
    """One row per invoice line (+) and credit-note line (−) in the period."""
    lo, hi = _bounds(d_from, d_to)
    params = {"lo": lo, "hi": hi}
    loc_s = loc_r = ""
    if p.get("location_id"):
        loc_s, loc_r = "AND s.location_id = :loc", "AND r.location_id = :loc"
        params["loc"] = p["location_id"]
    rows = db.execute(text(_FACTS_SQL.format(loc_s=loc_s, loc_r=loc_r)), params).mappings().all()
    out = []
    for r in rows:
        consigned = r["consignment_item_id"] is not None
        kind = "consignment" if consigned else "owned"
        if p.get("kind") in ("owned", "consignment") and p["kind"] != kind:
            continue
        if p.get("category_id") and r["category_id"] != p["category_id"]:
            continue
        if p.get("consignor_id") and r["consignor_id"] != p["consignor_id"]:
            continue
        qty = float(r["qty"] or 0)
        estimated = False
        if r["cost"] is not None:
            cost = float(r["cost"])
        elif consigned and r["ledger_cost"] is not None:
            cost = float(r["ledger_cost"])           # ledger sign already matches (reversal < 0)
        else:
            cost = qty * float(r["cost_price"] or 0)
            estimated = True
        out.append({
            "src": r["src"], "issued_at": r["issued_at"], "product_id": r["product_id"],
            "name": r["name"], "category_id": r["category_id"], "kind": kind,
            "consignor_id": r["consignor_id"], "supplier_id": r["default_supplier_id"],
            "qty": qty, "net": float(r["net"] or 0), "vat": float(r["vat"] or 0),
            "cost": cost, "estimated": estimated,
            "supplier_vat": float(r["supplier_vat"] or 0) if consigned else 0.0,
        })
    return out


def _agg(facts, keyfn):
    g = defaultdict(lambda: {"qty_sold": 0.0, "qty_returned": 0.0, "net": 0.0, "vat": 0.0,
                             "cost": 0.0, "supplier_vat": 0.0, "estimated": 0, "products": set()})
    for f in facts:
        a = g[keyfn(f)]
        if f["src"] == "sale":
            a["qty_sold"] += f["qty"]
        else:
            a["qty_returned"] += -f["qty"]
        a["net"] += f["net"]
        a["vat"] += f["vat"]
        a["cost"] += f["cost"]
        a["supplier_vat"] += f["supplier_vat"]
        a["estimated"] += 1 if f["estimated"] else 0
        a["products"].add(f["product_id"])
    return g


def _can_cost(user) -> bool:
    return perms.has(user, "reports_finance")


def _estimated_note(n: int) -> list[str]:
    return ([f"{n} سطراً بلا تكلفة محفوظة: حُسبت تكلفتها بمتوسط التكلفة الحالي (تقديرية)."]
            if n else [])


# ===================================================================== م١ / م٢

def _sales_grouped(db, user, p, *, by: str):
    facts = sales_facts(db, p["date_from"], p["date_to"], p)
    show_cost = _can_cost(user)
    cats = _names(db, "categories")
    consignors = _names(db, "consignors")
    suppliers = _names(db, "suppliers")
    if by == "item":
        groups = _agg(facts, lambda f: f["product_id"])
        names = {f["product_id"]: f["name"] for f in facts}
        who = {}
        for f in facts:
            who[f["product_id"]] = (consignors.get(f["consignor_id"]) if f["kind"] == "consignment"
                                    else suppliers.get(f["supplier_id"])) or "—"
    else:
        groups = _agg(facts, lambda f: f["category_id"])
    total_net = sum(a["net"] for a in groups.values())

    rows = []
    for k, a in groups.items():
        margin = a["net"] - a["cost"]
        row = {"net_qty": round(a["qty_sold"] - a["qty_returned"], 3),
               "qty_sold": round(a["qty_sold"], 3), "qty_returned": round(a["qty_returned"], 3),
               "net": _r2(a["net"]), "vat": _r2(a["vat"]), "share": _pct(a["net"], total_net)}
        if show_cost:
            row.update({"cost": _r2(a["cost"]), "margin": _r2(margin), "margin_pct": _pct(margin, a["net"])})
        if by == "item":
            row.update({"name": names.get(k, k), "supplier": who.get(k, "—")})
        else:
            row.update({"name": cats.get(k) or "بدون فئة", "products": len(a["products"])})
        rows.append(row)
    rows.sort(key=lambda r: -r["net"])

    cols = [_col("name", "الصنف" if by == "item" else "الفئة")]
    cols += [_col("supplier", "المورّد")] if by == "item" else [_col("products", "عدد الأصناف", "int")]
    cols += [_col("qty_sold", "المباع", "qty"), _col("qty_returned", "المرتجع", "qty"),
             _col("net_qty", "صافي الكمية", "qty"), _col("net", "صافي المبيعات", "money"),
             _col("vat", "الضريبة", "money")]
    if show_cost:
        cols += [_col("cost", "التكلفة", "money"), _col("margin", "الهامش", "money"),
                 _col("margin_pct", "الهامش %", "percent")]
    cols += [_col("share", "من المبيعات %", "percent")]

    tot_cost = sum(a["cost"] for a in groups.values())
    totals = {"name": "الإجمالي",
              "qty_sold": round(sum(r["qty_sold"] for r in rows), 3),
              "qty_returned": round(sum(r["qty_returned"] for r in rows), 3),
              "net_qty": round(sum(r["net_qty"] for r in rows), 3),
              "net": _r2(total_net), "vat": _r2(sum(a["vat"] for a in groups.values())),
              "share": 100.0 if rows else None}
    if by != "item":
        totals["products"] = len({f["product_id"] for f in facts})
    if show_cost:
        totals.update({"cost": _r2(tot_cost), "margin": _r2(total_net - tot_cost),
                       "margin_pct": _pct(total_net - tot_cost, total_net)})

    summary = [{"label": "صافي المبيعات", "value": _r2(total_net), "type": "money"},
               {"label": "الضريبة", "value": totals["vat"], "type": "money"},
               {"label": "عدد الأصناف المباعة", "value": len({f["product_id"] for f in facts}), "type": "int"}]
    if show_cost:
        summary.append({"label": "الهامش", "value": totals["margin"], "type": "money"})
        summary.append({"label": "الهامش %", "value": totals["margin_pct"], "type": "percent"})
    notes = ["المبالغ قبل الضريبة، بعد خصم المرتجعات في الفترة."]
    if show_cost:
        notes += ["تكلفة الأمانة هي مستحق المورّد قبل ضريبته، وتكلفة البضاعة المملوكة متوسط التكلفة لحظة البيع."]
        notes += _estimated_note(sum(a["estimated"] for a in groups.values()))
    return {"filters": _filter_label(db, p), "summary": summary,
            "sections": [{"title": "", "columns": cols, "rows": rows, "totals": totals if rows else None}],
            "notes": notes}


def sales_by_item(db, user, p):
    return _sales_grouped(db, user, p, by="item")


def sales_by_category(db, user, p):
    return _sales_grouped(db, user, p, by="category")


# ===================================================================== م٣

def _on_hand(db) -> tuple[dict, dict]:
    """(remaining by product, consignor by product) — owned stock or open consignment lots."""
    rem, who = {}, {}
    for pid, stock in db.execute(text(
            "SELECT id, stock FROM products WHERE NOT is_kit AND NOT is_consignment")).all():
        rem[pid] = float(stock or 0)
    for pid, cid, q in db.execute(text(
            "SELECT product_id, MIN(consignor_id), SUM(qty_remaining) FROM consignment_items "
            "WHERE status = 'active' GROUP BY product_id")).all():
        rem[pid] = float(q or 0)
        who[pid] = cid
    return rem, who


def top_bottom(db, user, p):
    facts = sales_facts(db, p["date_from"], p["date_to"], p)
    groups = _agg(facts, lambda f: f["product_id"])
    rem, who = _on_hand(db)
    consignors = _names(db, "consignors")
    _, hi = _bounds(p["date_from"], p["date_to"])
    last = {r[0]: r[1] for r in db.execute(text(
        "SELECT si.product_id, MAX(s.issued_at) FROM sale_items si JOIN sales s ON s.id = si.sale_id "
        "WHERE s.issued_at < :hi GROUP BY si.product_id"), {"hi": hi}).all()}

    def last_day(pid):
        ts = last.get(pid)
        return ts.astimezone(KSA).date().isoformat() if ts else None

    metric = "net" if p["metric"] == "value" else "qty"

    def val(a):
        return a["net"] if metric == "net" else a["qty_sold"] - a["qty_returned"]

    names = {f["product_id"]: f["name"] for f in facts}
    top = sorted(((pid, a) for pid, a in groups.items() if val(a) > 0), key=lambda t: -val(t[1]))[:p["limit"]]

    # slow movers: products in stock (respecting the filters), least sold first, unsold included
    cond, prm = ["p.is_active", "NOT p.is_kit"], {}
    if p.get("category_id"):
        cond.append("p.category_id = :cat"); prm["cat"] = p["category_id"]
    if p.get("kind") == "owned":
        cond.append("NOT p.is_consignment")
    elif p.get("kind") == "consignment":
        cond.append("p.is_consignment")
    pool = db.execute(text(f"SELECT p.id, p.name, p.is_consignment FROM products p WHERE {' AND '.join(cond)}"),
                      prm).all()
    cands = []
    for pid, name, is_cons in pool:
        if rem.get(pid, 0) <= 0:
            continue
        if p.get("consignor_id") and who.get(pid) != p["consignor_id"]:
            continue
        a = groups.get(pid)
        cands.append((pid, names.get(pid, name), a, val(a) if a else 0.0))
    cands.sort(key=lambda t: (t[3], t[1] or ""))
    bottom = cands[:p["limit"]]

    def row(rank, pid, name, a):
        return {"rank": rank, "name": name,
                "supplier": consignors.get(who.get(pid)) if who.get(pid) else "مملوك",
                "net": _r2(a["net"]) if a else 0.0,
                "qty": round(a["qty_sold"] - a["qty_returned"], 3) if a else 0.0,
                "remaining": round(rem.get(pid, 0), 3), "last_sale": last_day(pid) or "لم يُبع"}

    cols = [_col("rank", "الترتيب", "int"), _col("name", "الصنف"), _col("supplier", "المورّد"),
            _col("net", "صافي المبيعات", "money"), _col("qty", "الكمية", "qty"),
            _col("remaining", "المتبقي", "qty"), _col("last_sale", "آخر بيع", "date")]
    basis = "القيمة" if metric == "net" else "الكمية"
    return {
        "filters": _filter_label(db, p) + [f"الترتيب حسب {basis}"],
        "summary": [{"label": "أصناف بيعت في الفترة", "value": len([1 for a in groups.values() if val(a) > 0]), "type": "int"},
                    {"label": "أصناف متوفرة لم تُبع", "value": len([1 for c in cands if c[3] <= 0]), "type": "int"}],
        "sections": [
            {"title": f"الأعلى مبيعاً ({len(top)})", "columns": cols,
             "rows": [row(i + 1, pid, names.get(pid), a) for i, (pid, a) in enumerate(top)], "totals": None},
            {"title": f"الأقل مبيعاً من المتوفر ({len(bottom)})", "columns": cols,
             "rows": [row(i + 1, pid, n, a) for i, (pid, n, a, _) in enumerate(bottom)], "totals": None},
        ],
        "notes": ["الأقل مبيعاً يشمل الأصناف المتوفرة التي لم تُبع في الفترة، لمعرفة ما يُعاد طلبه أو يُرجَع للمورّد."],
    }


# ===================================================================== خ١

def stock_valuation(db, user, p):
    show_cost = _can_cost(user)
    vat_on, rate = _vat(db)
    as_of = p["as_of"]
    historical = as_of < today()
    cats = _names(db, "categories")
    suppliers = _names(db, "suppliers")
    consignors = _names(db, "consignors")

    def net_price(price, exempt):
        price = float(price or 0)
        return price / (1 + rate / 100) if (vat_on and rate and not exempt) else price

    rows = []
    if p.get("kind") in ("all", "owned") and not p.get("consignor_id"):
        cond, prm = ["NOT p.is_kit", "NOT p.is_consignment"], {}
        if p.get("category_id"):
            cond.append("p.category_id = :cat"); prm["cat"] = p["category_id"]
        prods = db.execute(text(
            "SELECT p.id, p.name, p.category_id, p.default_supplier_id, p.stock, p.cost_price, p.price, "
            f"p.is_tax_exempt FROM products p WHERE {' AND '.join(cond)}"), prm).mappings().all()
        qty_at = {}
        if historical:
            _, hi = _bounds(as_of, as_of)
            hi_naive = hi.replace(tzinfo=None)                 # stock_movements.created_at is naive UTC
            qty_at = {r[0]: float(r[1] or 0) for r in db.execute(text(
                "SELECT DISTINCT ON (product_id) product_id, balance_after FROM stock_movements "
                "WHERE created_at < :hi ORDER BY product_id, created_at DESC, id DESC"), {"hi": hi_naive}).all()}
        for r in prods:
            q = qty_at.get(r["id"], 0.0) if historical else float(r["stock"] or 0)
            if abs(q) < 1e-9:
                continue
            rows.append({"name": r["name"], "kind": "owned", "kind_label": "مملوك",
                         "supplier": suppliers.get(r["default_supplier_id"]) or "—",
                         "category": cats.get(r["category_id"]) or "—", "qty": round(q, 3),
                         "cost": _r2(q * float(r["cost_price"] or 0)),
                         "sale": _r2(q * net_price(r["price"], r["is_tax_exempt"]))})

    if p.get("kind") in ("all", "consignment"):
        cond, prm = ["ci.status = 'active'", "ci.qty_remaining > 0"], {}
        if p.get("category_id"):
            cond.append("p.category_id = :cat"); prm["cat"] = p["category_id"]
        if p.get("consignor_id"):
            cond.append("ci.consignor_id = :c"); prm["c"] = p["consignor_id"]
        lots = db.execute(text(
            "SELECT ci.*, p.name AS pname, p.category_id, p.is_tax_exempt FROM consignment_items ci "
            f"JOIN products p ON p.id = ci.product_id WHERE {' AND '.join(cond)}"), prm).mappings().all()
        by_prod = {}
        for l in lots:
            q = float(l["qty_remaining"] or 0)
            unit_cost = float(cc.supplier_unit_net(l["pricing_model"] or cc.PERCENT, l["unit_price"],
                                                   l["commission_percent"] or 0, l["supplier_price"],
                                                   rate if vat_on else 0))
            r = by_prod.setdefault((l["product_id"], l["consignor_id"]), {
                "name": l["pname"], "kind": "consignment", "kind_label": "أمانة",
                "supplier": consignors.get(l["consignor_id"]) or "—",
                "category": cats.get(l["category_id"]) or "—", "qty": 0.0, "cost": 0.0, "sale": 0.0})
            r["qty"] = round(r["qty"] + q, 3)
            r["cost"] = _r2(r["cost"] + q * unit_cost)
            r["sale"] = _r2(r["sale"] + q * net_price(l["unit_price"], l["is_tax_exempt"]))
        rows += list(by_prod.values())

    rows.sort(key=lambda r: (r["kind"] != "owned", r["name"] or ""))

    def part(kind):
        sel = [r for r in rows if r["kind"] == kind]
        return (round(sum(r["qty"] for r in sel), 3), _r2(sum(r["cost"] for r in sel)),
                _r2(sum(r["sale"] for r in sel)))

    oq, oc, os_ = part("owned")
    cq, ccost, cs = part("consignment")
    cols = [_col("name", "الصنف"), _col("kind_label", "النوع"), _col("supplier", "المورّد"),
            _col("category", "الفئة"), _col("qty", "الرصيد", "qty")]
    if show_cost:
        cols.append(_col("cost", "القيمة بالتكلفة", "money"))
    cols.append(_col("sale", "القيمة بسعر البيع (قبل الضريبة)", "money"))
    if not show_cost:
        for r in rows:
            r.pop("cost", None)
    totals = {"name": "الإجمالي", "qty": round(oq + cq, 3), "sale": _r2(os_ + cs)}
    if show_cost:
        totals["cost"] = _r2(oc + ccost)

    summary = [{"label": "المملوك بسعر البيع", "value": os_, "type": "money"},
               {"label": "الأمانات بسعر البيع", "value": cs, "type": "money"}]
    if show_cost:
        summary = [{"label": "المملوك بالتكلفة", "value": oc, "type": "money"}] + summary + \
                  [{"label": "مستحق الموردين عن الأمانات المتبقية", "value": ccost, "type": "money"}]
    notes = ["الأمانة ليست أصلاً من أصول المنشأة: تُعرض منفصلة، وتكلفتها مستحق المورّد عند بيعها."]
    if historical:
        notes.append("رصيد البضاعة المملوكة في التاريخ المختار من حركة المخزون، بمتوسط التكلفة الحالي. "
                     "أرصدة الأمانات حالية.")
    return {"filters": _filter_label(db, p, period=False, as_of=True), "summary": summary,
            "sections": [{"title": "", "columns": cols, "rows": rows, "totals": totals if rows else None}],
            "notes": notes}


# ===================================================================== خ٢

def consignment_sell_through(db, user, p):
    cond, prm = ["TRUE"], {}
    if p.get("consignor_id"):
        cond.append("ci.consignor_id = :c"); prm["c"] = p["consignor_id"]
    if p.get("category_id"):
        cond.append("pr.category_id = :cat"); prm["cat"] = p["category_id"]
    rows_ = db.execute(text(f"""
        SELECT ci.consignor_id,
               SUM(ci.qty_received) AS received, SUM(ci.returned_qty) AS to_supplier,
               SUM(CASE WHEN ci.status = 'active' THEN ci.qty_remaining ELSE 0 END) AS remaining,
               SUM(CASE WHEN ci.status = 'active' THEN ci.qty_remaining * ci.unit_price ELSE 0 END) AS remaining_value,
               MIN(CASE WHEN ci.status = 'active' AND ci.qty_remaining > 0 THEN ci.created_at END) AS oldest,
               COUNT(*) AS lots
        FROM consignment_items ci JOIN products pr ON pr.id = ci.product_id
        WHERE {' AND '.join(cond)} GROUP BY ci.consignor_id"""), prm).mappings().all()
    sold = {r[0]: float(r[1] or 0) for r in db.execute(text(f"""
        SELECT ci.consignor_id, SUM(cl.qty) FROM consignment_ledger cl
        JOIN consignment_items ci ON ci.id = cl.consignment_item_id
        JOIN products pr ON pr.id = ci.product_id
        WHERE cl.entry_type IN ('accrual','reversal') AND {' AND '.join(cond)}
        GROUP BY ci.consignor_id"""), prm).all()}
    names = _names(db, "consignors")
    now = datetime.now()
    rows = []
    for r in rows_:
        rec = float(r["received"] or 0)
        s = sold.get(r["consignor_id"], 0.0)
        oldest = r["oldest"]
        rows.append({"name": names.get(r["consignor_id"]) or "—", "lots": int(r["lots"] or 0),
                     "received": round(rec, 3), "sold": round(s, 3),
                     "to_supplier": round(float(r["to_supplier"] or 0), 3),
                     "remaining": round(float(r["remaining"] or 0), 3),
                     "sell_through": _pct(s, rec),
                     "remaining_value": _r2(r["remaining_value"]),
                     "oldest_days": (now - oldest).days if oldest else None})
    rows.sort(key=lambda r: -(r["sell_through"] or 0))
    cols = [_col("name", "المورّد"), _col("lots", "الدفعات", "int"), _col("received", "المستلم", "qty"),
            _col("sold", "المباع", "qty"), _col("to_supplier", "المرتجع للمورّد", "qty"),
            _col("remaining", "المتبقي", "qty"), _col("sell_through", "نسبة البيع %", "percent"),
            _col("remaining_value", "قيمة المتبقي بسعر البيع", "money"),
            _col("oldest_days", "أقدم قطعة (يوم)", "int")]
    rec_t = sum(r["received"] for r in rows)
    sold_t = sum(r["sold"] for r in rows)
    totals = {"name": "الإجمالي", "lots": sum(r["lots"] for r in rows), "received": round(rec_t, 3),
              "sold": round(sold_t, 3), "to_supplier": round(sum(r["to_supplier"] for r in rows), 3),
              "remaining": round(sum(r["remaining"] for r in rows), 3), "sell_through": _pct(sold_t, rec_t),
              "remaining_value": _r2(sum(r["remaining_value"] for r in rows))}
    return {"filters": _filter_label(db, {**p, "kind": "all"}, period=False) or ["كل الأمانات حتى اليوم"],
            "summary": [{"label": "الموردون", "value": len(rows), "type": "int"},
                        {"label": "نسبة البيع الإجمالية", "value": totals["sell_through"], "type": "percent"},
                        {"label": "قيمة المتبقي (شامل الضريبة)", "value": totals["remaining_value"], "type": "money"}],
            "sections": [{"title": "", "columns": cols, "rows": rows, "totals": totals if rows else None}],
            "notes": ["نسبة البيع = المباع ÷ المستلم. النسبة المنخفضة مع قطع قديمة تعني مراجعة المورّد "
                      "أو إرجاع البضاعة عند انتهاء مدة الاتفاق."]}


# ===================================================================== ف١

def _previous_period(d_from: date, d_to: date) -> tuple[date, date]:
    first_of_month = d_from.day == 1
    last_of_month = (d_to + timedelta(days=1)).day == 1
    if first_of_month and last_of_month and d_from.month == d_to.month:   # a whole month → the month before
        prev_to = d_from - timedelta(days=1)
        return prev_to.replace(day=1), prev_to
    span = (d_to - d_from).days + 1
    return d_from - timedelta(days=span), d_from - timedelta(days=1)


def _pl(facts):
    o = [f for f in facts if f["kind"] == "owned"]
    c = [f for f in facts if f["kind"] == "consignment"]
    net_o, net_c = sum(f["net"] for f in o), sum(f["net"] for f in c)
    cogs, dues = sum(f["cost"] for f in o), sum(f["cost"] for f in c)
    net = net_o + net_c
    return {"net": net, "net_owned": net_o, "net_cons": net_c, "cogs": cogs, "dues": dues,
            "gross": net - cogs - dues, "owned_margin": net_o - cogs, "commission": net_c - dues,
            "estimated": sum(1 for f in facts if f["estimated"])}


def gross_profit(db, user, p):
    cur = _pl(sales_facts(db, p["date_from"], p["date_to"], p))
    pf, pt = _previous_period(p["date_from"], p["date_to"])
    prev = _pl(sales_facts(db, pf, pt, p))

    def chg(a, b):
        return round((a - b) * 100 / abs(b), 1) if b else None

    lines = [("net", "صافي المبيعات (بعد المرتجعات، قبل الضريبة)", True),
             ("net_owned", "   منها بضاعة مملوكة", False), ("net_cons", "   منها أمانات", False),
             ("cogs", "تكلفة البضاعة المملوكة المباعة", False),
             ("dues", "مستحق موردي الأمانات (قبل ضريبتهم)", False),
             ("owned_margin", "ربح البضاعة المملوكة", False), ("commission", "عمولة الأمانات", False),
             ("gross", "مجمل الربح", True)]
    rows = [{"item": label, "current": _r2(cur[k]), "previous": _r2(prev[k]), "change": chg(cur[k], prev[k]),
             "_bold": bold} for k, label, bold in lines]
    rows.append({"item": "هامش مجمل الربح %", "current": _pct(cur["gross"], cur["net"]),
                 "previous": _pct(prev["gross"], prev["net"]), "change": None, "_bold": True, "_pct": True})
    cols = [_col("item", "البند"), _col("current", "الفترة", "money"),
            _col("previous", "الفترة السابقة", "money"), _col("change", "التغيّر %", "percent")]
    return {"filters": _filter_label(db, p) + [f"مقارنةً بـ {ltr(pf.isoformat())} — {ltr(pt.isoformat())}"],
            "summary": [{"label": "صافي المبيعات", "value": _r2(cur["net"]), "type": "money"},
                        {"label": "مجمل الربح", "value": _r2(cur["gross"]), "type": "money"},
                        {"label": "هامش مجمل الربح %", "value": _pct(cur["gross"], cur["net"]), "type": "percent"},
                        {"label": "التغيّر عن الفترة السابقة %", "value": chg(cur["gross"], prev["gross"]),
                         "type": "percent"}],
            "sections": [{"title": "", "columns": cols, "rows": rows, "totals": None}],
            "notes": ["يُفصل ربح البضاعة المملوكة (السعر − التكلفة) عن عمولة الأمانات "
                      "(السعر − مستحق المورّد)، لأن مخاطرهما مختلفة."]
                     + _estimated_note(cur["estimated"])}


# ===================================================================== ف٢

def profit_by_supplier(db, user, p):
    facts = sales_facts(db, p["date_from"], p["date_to"], p)
    consignors = {r["id"]: r for r in db.execute(text(
        "SELECT c.id, c.name, c.default_pricing_model, COALESCE(s.vat_registered, false) AS vat "
        "FROM consignors c LEFT JOIN suppliers s ON s.id = c.supplier_id")).mappings().all()}
    suppliers = {r["id"]: r for r in db.execute(text(
        "SELECT id, name, vat_registered AS vat FROM suppliers")).mappings().all()}
    groups = _agg(facts, lambda f: (f["kind"], f["consignor_id"] if f["kind"] == "consignment" else f["supplier_id"]))
    rows = []
    for (kind, sid), a in groups.items():
        if kind == "consignment":
            c = consignors.get(sid) or {}
            name, pricing, vat = c.get("name") or "—", PRICING_LABELS.get(c.get("default_pricing_model"), "—"), c.get("vat")
        else:
            s = suppliers.get(sid) or {}
            name, pricing, vat = s.get("name") or "بدون مورّد", "مملوك", s.get("vat")
        margin = a["net"] - a["cost"]
        rows.append({"name": name, "pricing": pricing, "vat": "مسجل" if vat else "غير مسجل",
                     "net": _r2(a["net"]), "cost": _r2(a["cost"]), "supplier_vat": _r2(a["supplier_vat"]),
                     "margin": _r2(margin), "margin_pct": _pct(margin, a["net"])})
    rows.sort(key=lambda r: -r["net"])
    net = sum(r["net"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    cols = [_col("name", "المورّد"), _col("pricing", "التسعير"), _col("vat", "الضريبة"),
            _col("net", "صافي المبيعات", "money"), _col("cost", "مستحق المورّد / التكلفة", "money"),
            _col("supplier_vat", "ضريبة المورّد", "money"), _col("margin", "هامش المتجر", "money"),
            _col("margin_pct", "الهامش %", "percent")]
    totals = {"name": "الإجمالي", "net": _r2(net), "cost": _r2(cost),
              "supplier_vat": _r2(sum(r["supplier_vat"] for r in rows)),
              "margin": _r2(net - cost), "margin_pct": _pct(net - cost, net)}
    return {"filters": _filter_label(db, p),
            "summary": [{"label": "صافي المبيعات", "value": totals["net"], "type": "money"},
                        {"label": "مستحق الموردين / التكلفة", "value": totals["cost"], "type": "money"},
                        {"label": "هامش المتجر", "value": totals["margin"], "type": "money"},
                        {"label": "الهامش %", "value": totals["margin_pct"], "type": "percent"}],
            "sections": [{"title": "", "columns": cols, "rows": rows, "totals": totals if rows else None}],
            "notes": ["للأمانات: التكلفة مستحق المورّد قبل ضريبته. للبضاعة المملوكة: تكلفة البضاعة المباعة، "
                      "مجمّعة حسب المورّد الافتراضي للصنف."] + _estimated_note(sum(a["estimated"] for a in groups.values()))}


# ===================================================================== ف٣

def consignor_payables(db, user, p):
    cond, prm = ["TRUE"], {"f": p["date_from"], "t": p["date_to"]}
    if p.get("consignor_id"):
        cond.append("c.id = :c"); prm["c"] = p["consignor_id"]
    rows_ = db.execute(text(f"""
        SELECT c.id, c.name, COALESCE(s.vat_registered, false) AS vat,
          COALESCE(SUM(CASE WHEN {_LOCAL_DATE} < :f THEN cl.amount END), 0) AS opening,
          COALESCE(SUM(CASE WHEN {_LOCAL_DATE} BETWEEN :f AND :t AND cl.entry_type IN ('accrual','reversal')
                       THEN cl.amount END), 0) AS due,
          COALESCE(-SUM(CASE WHEN {_LOCAL_DATE} BETWEEN :f AND :t AND cl.entry_type = 'payout'
                        THEN cl.amount END), 0) AS paid,
          COUNT(CASE WHEN {_LOCAL_DATE} BETWEEN :f AND :t AND cl.entry_type = 'payout'
                     AND COALESCE(s.vat_registered, false) AND COALESCE(cl.doc_type, '') <> 'tax_invoice'
                     THEN 1 END) AS undocumented
        FROM consignors c
        LEFT JOIN suppliers s ON s.id = c.supplier_id
        LEFT JOIN consignment_ledger cl ON cl.consignor_id = c.id AND {_LOCAL_DATE} <= :t
        WHERE {' AND '.join(cond)}
        GROUP BY c.id, c.name, s.vat_registered"""), prm).mappings().all()
    rows = []
    for r in rows_:
        opening, due, paid = _r2(r["opening"]), _r2(r["due"]), _r2(r["paid"])
        if not (opening or due or paid):
            continue
        rows.append({"name": r["name"], "opening": opening, "due": due, "paid": paid,
                     "closing": _r2(opening + due - paid),
                     "doc": "فاتورة ضريبية من المورّد" if r["vat"] else "سند قبض",
                     "warn": int(r["undocumented"] or 0)})
    rows.sort(key=lambda r: -r["closing"])
    cols = [_col("name", "المورّد"), _col("opening", "رصيد أول المدة", "money"),
            _col("due", "مستحق الفترة (شامل ضريبته)", "money"), _col("paid", "المدفوع", "money"),
            _col("closing", "رصيد آخر المدة", "money"), _col("doc", "مستند الدفع المطلوب")]
    tot = {k: _r2(sum(r[k] for r in rows)) for k in ("opening", "due", "paid", "closing")}
    warn = sum(r["warn"] for r in rows)
    notes = ["هذه أعمار الذمم الدائنة للأمانات، ومنها تُرحّل فواتير الموردين إلى نظام المحاسبة."]
    if warn:
        notes.append(f"تنبيه: {warn} دفعة لمورّد مسجل في الضريبة لم تُسجَّل معها فاتورته الضريبية.")
    for r in rows:
        r.pop("warn")
    return {"filters": _filter_label(db, {**p, "kind": "all", "category_id": None}),
            "summary": [{"label": "رصيد أول المدة", "value": tot["opening"], "type": "money"},
                        {"label": "مستحق الفترة", "value": tot["due"], "type": "money"},
                        {"label": "المدفوع", "value": tot["paid"], "type": "money"},
                        {"label": "رصيد آخر المدة", "value": tot["closing"], "type": "money"}],
            "sections": [{"title": "", "columns": cols, "rows": rows,
                          "totals": {"name": "الإجمالي", **tot} if rows else None}],
            "notes": notes}


# ===================================================================== registry

# key: (code, category, title, filters, fn)
REPORTS = {
    "sales_by_item": ("م١", "sales", "المبيعات حسب الصنف",
                      ["period", "location", "category", "consignor", "kind"], sales_by_item),
    "sales_by_category": ("م٢", "sales", "المبيعات حسب الفئة",
                          ["period", "location", "kind"], sales_by_category),
    "top_bottom": ("م٣", "sales", "الأكثر والأقل مبيعاً",
                   ["period", "location", "category", "consignor", "kind", "metric", "limit"], top_bottom),
    "stock_valuation": ("خ١", "inventory", "أرصدة المخزون وقيمته",
                        ["as_of", "category", "consignor", "kind"], stock_valuation),
    "consignment_sell_through": ("خ٢", "inventory", "الأمانات حسب المورّد (نسبة البيع)",
                                 ["category", "consignor"], consignment_sell_through),
    "gross_profit": ("ف١", "finance", "ملخص مجمل الربح", ["period", "location", "kind"], gross_profit),
    "profit_by_supplier": ("ف٢", "finance", "الربحية حسب المورّد",
                           ["period", "location", "consignor", "kind"], profit_by_supplier),
    "consignor_payables": ("ف٣", "finance", "مستحقات موردي الأمانات",
                           ["period", "consignor"], consignor_payables),
}

DESCRIPTIONS = {
    "sales_by_item": "ما الذي بِعناه، وبكم، وبأي هامش؟",
    "sales_by_category": "أي الفئات تحمل المبيعات؟",
    "top_bottom": "أي الأصناف نزيدها وأيها نرجعها؟",
    "stock_valuation": "ماذا لدينا الآن، وبكم تكلفة وبكم بيعاً؟",
    "consignment_sell_through": "أي مورّد تُباع بضاعته، وأيّها راكدة؟",
    "gross_profit": "كم ربحنا هذه الفترة مقارنةً بالسابقة؟",
    "profit_by_supplier": "كم باع كل مورّد، وكم له، وكم هامشنا؟",
    "consignor_payables": "كم ندين لكل مورّد، وكم دفعنا، وما الرصيد؟",
}


def can_category(user, category: str) -> bool:
    return perms.has(user, CATEGORIES[category][1])


def catalog(user) -> list[dict]:
    out = []
    for cat, (label, _perm) in CATEGORIES.items():
        if not can_category(user, cat):
            continue
        out.append({"key": cat, "label": label, "reports": [
            {"key": k, "code": v[0], "title": v[2], "filters": v[3], "description": DESCRIPTIONS.get(k, "")}
            for k, v in REPORTS.items() if v[1] == cat]})
    return out


def run(db, user, key: str, raw_params: dict) -> dict:
    if key not in REPORTS:
        raise HTTPException(status_code=404, detail="التقرير غير موجود")
    code, cat, title, _filters, fn = REPORTS[key]
    if not can_category(user, cat):
        raise HTTPException(status_code=403, detail=f"ليست لديك صلاحية: {perms.CATALOG[CATEGORIES[cat][1]][0]}")
    p = parse_params(raw_params)
    body = fn(db, user, p)
    return {"key": key, "code": code, "category": cat, "category_label": CATEGORIES[cat][0],
            "title": title, "generated_at": ltr(datetime.now(KSA).strftime("%Y-%m-%d %H:%M")),
            "params": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in p.items()},
            **body}
