"""Release 2o — change the selling price of consigned goods still on hand.

* One lot by hand, or many at once from an Odoo product export (the same file the
  2m import reads): preview old → new, then apply.
* Only the quantity not yet sold is affected: invoice lines already issued keep their
  price, and the supplier's dues already accrued keep their amounts.
* Percent-model lots: the supplier's due follows the new price at the next sale.
  Fixed-model lots: the supplier's price stays unless the file (or the user) gives a new
  one; a price that leaves the shop no margin is applied with a warning, as at intake.
* Every change is logged in consignment_price_changes (who, when, old, new, source).
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

import consignment_calc as cc
from names import norm_name
from database import Consignor, ConsignmentItem, ConsignmentPriceChange, Product

EPS = 0.005


def _r2(x) -> float | None:
    return None if x is None else float(cc.q2(cc.d(x)))


def margin_warning(model: str, unit_price: float, supplier_price: float | None) -> str | None:
    if model != cc.FIXED or supplier_price is None:
        return None
    net = float(cc.q2(cc.d(unit_price) / cc.d("1.15")))
    if supplier_price >= net:
        return (f"سعر المورّد ({supplier_price:.2f}) لا يقل عن سعر البيع قبل الضريبة ({net:.2f}) — "
                f"لا يبقى هامش للمتجر")
    return None


def apply_change(db: Session, ci: ConsignmentItem, new_price: float, new_supplier_price: float | None,
                 *, source: str, user, note: str | None = None) -> dict | None:
    """Change one lot. Returns the change (or None when nothing changed). Does not commit."""
    if ci.status != "active" or float(ci.qty_remaining or 0) <= 0:
        raise HTTPException(status_code=400, detail="لا يمكن تعديل سعر دفعة مباعة بالكامل أو مُرجعة")
    new_price = _r2(new_price)
    if new_price is None or new_price <= 0:
        raise HTTPException(status_code=400, detail="سعر البيع يجب أن يكون أكبر من صفر")
    model = ci.pricing_model or cc.PERCENT
    old_sp = _r2(ci.supplier_price)
    new_sp = old_sp
    if model == cc.FIXED and new_supplier_price is not None:
        if new_supplier_price < 0:
            raise HTTPException(status_code=400, detail="سعر المورّد لا يكون سالباً")
        new_sp = _r2(new_supplier_price)
    old_price = _r2(ci.unit_price)
    if abs(new_price - old_price) < EPS and (new_sp == old_sp):
        return None
    db.add(ConsignmentPriceChange(
        consignment_item_id=ci.id, consignor_id=ci.consignor_id, qty_remaining=ci.qty_remaining,
        old_unit_price=old_price, new_unit_price=new_price, old_supplier_price=old_sp,
        new_supplier_price=new_sp if model == cc.FIXED else None, source=source,
        note=(note or "").strip()[:500] or None, changed_by=getattr(user, "id", None)))
    ci.unit_price = new_price
    if model == cc.FIXED:
        ci.supplier_price = new_sp
    prod = db.query(Product).filter(Product.id == ci.product_id).first()
    if prod is not None and prod.is_consignment:
        prod.price = new_price                           # what lookups and labels show
        if model == cc.FIXED and new_sp is not None:
            prod.cost_price = new_sp
    return {"lot_id": ci.id, "old_price": old_price, "new_price": new_price,
            "old_supplier_price": old_sp, "new_supplier_price": new_sp,
            "warning": margin_warning(model, new_price, new_sp)}


# ===================================================================== from an Odoo export

def plan(db: Session, rows: list[dict], opts: dict) -> dict:
    """Match file rows to active lots and work out the new prices. Writes nothing.

    opts: price_includes_vat (bool), update_supplier_price (bool),
          supplier_price_source ('cost' | 'vendor_price')."""
    vat = cc.d("1") if opts.get("price_includes_vat") else cc.d("1.15")
    lots = (db.query(ConsignmentItem, Product)
            .join(Product, Product.id == ConsignmentItem.product_id)
            .filter(ConsignmentItem.status == "active", ConsignmentItem.qty_remaining > 0).all())
    by_code, by_name = {}, {}
    for ci, p in lots:
        for code in {ci.barcode, p.barcode} - {None, ""}:
            by_code.setdefault(code.strip(), []).append(ci)
        by_name.setdefault(norm_name(p.name), []).append(ci)
    consignors = {c.id: c for c in db.query(Consignor).all()}
    names = {}
    for c in consignors.values():
        names[norm_name(c.name)] = c.id
        if c.odoo_name:
            names[norm_name(c.odoo_name)] = c.id
    pnames = {p.id: p.name for _, p in lots}

    changes, unchanged, not_found, no_price = [], 0, [], []
    touched = set()
    for r in rows:
        found = []
        if r.get("barcode"):
            found = by_code.get(r["barcode"].strip(), [])
        if not found and r.get("ref"):
            found = by_code.get(r["ref"].strip(), [])
        if not found and r.get("name"):
            found = by_name.get(norm_name(r["name"]), [])
        cid = names.get(norm_name(r.get("vendor"))) if r.get("vendor") else None
        if cid is not None and any(ci.consignor_id == cid for ci in found):
            found = [ci for ci in found if ci.consignor_id == cid]
        if not found:
            not_found.append({"line": r.get("line"), "name": r.get("name"), "barcode": r.get("barcode")})
            continue
        if r.get("price") is None or float(r["price"]) <= 0:
            no_price.append({"line": r.get("line"), "name": r.get("name")})
            continue
        new_price = float(cc.q2(cc.d(r["price"]) * vat))
        for ci in found:
            if ci.id in touched:                              # the same lot twice in the file: first wins
                continue
            touched.add(ci.id)
            model = ci.pricing_model or cc.PERCENT
            old_sp = _r2(ci.supplier_price)
            new_sp = old_sp
            if model == cc.FIXED and opts.get("update_supplier_price"):
                src = r.get("vendor_price") if opts.get("supplier_price_source") == "vendor_price" else r.get("cost")
                if src is not None and float(src) >= 0:
                    new_sp = _r2(src)
            old_price = _r2(ci.unit_price)
            if abs(new_price - old_price) < EPS and new_sp == old_sp:
                unchanged += 1
                continue
            c = consignors.get(ci.consignor_id)
            changes.append({
                "lot_id": ci.id, "line": r.get("line"), "name": pnames.get(ci.product_id) or r.get("name"),
                "barcode": ci.barcode, "consignor": c.name if c else "—", "model": model,
                "qty_remaining": float(ci.qty_remaining or 0),
                "old_price": old_price, "new_price": new_price,
                "change_pct": round((new_price - old_price) * 100 / old_price, 1) if old_price else None,
                "old_supplier_price": old_sp, "new_supplier_price": new_sp,
                "warning": margin_warning(model, new_price, new_sp)})
    # a hint when the file's prices look like they are on the other side of VAT
    ratios = [c["new_price"] / c["old_price"] for c in changes if c["old_price"]]
    vat_hint = None
    if len(ratios) >= 3:
        if sum(1 for x in ratios if abs(x - 1.15) < 0.005) / len(ratios) >= 0.6:
            vat_hint = "معظم الأسعار الجديدة أعلى بـ 15% بالضبط: ربما أسعار الملف شاملة الضريبة — فعّل «أسعار الملف شاملة الضريبة»."
        elif sum(1 for x in ratios if abs(x - 1 / 1.15) < 0.005) / len(ratios) >= 0.6:
            vat_hint = "معظم الأسعار الجديدة أقل بـ 15% بالضبط: ربما أسعار الملف قبل الضريبة — ألغِ «أسعار الملف شاملة الضريبة»."
    return {"changes": changes, "unchanged": unchanged, "not_found": not_found, "no_price": no_price,
            "lots_not_in_file": len({ci.id for ci, _ in lots} - touched), "vat_hint": vat_hint}


def commit(db: Session, rows: list[dict], opts: dict, user, lot_ids: list[int] | None = None) -> dict:
    """Apply the plan (optionally only the lots ticked in the preview)."""
    p = plan(db, rows, opts)
    wanted = set(lot_ids) if lot_ids is not None else None
    applied, warnings = [], []
    lots = {ci.id: ci for ci in db.query(ConsignmentItem).filter(
        ConsignmentItem.id.in_([c["lot_id"] for c in p["changes"]] or [0])).with_for_update().all()}
    for c in p["changes"]:
        if wanted is not None and c["lot_id"] not in wanted:
            continue
        res = apply_change(db, lots[c["lot_id"]], c["new_price"], c["new_supplier_price"],
                           source="odoo", user=user, note="تحديث الأسعار من أودو")
        if res:
            applied.append(res)
            if res["warning"]:
                warnings.append(f"{c['name']}: {res['warning']}")
    db.commit()
    return {"applied": len(applied), "warnings": warnings, "not_found": len(p["not_found"]),
            "unchanged": p["unchanged"]}
