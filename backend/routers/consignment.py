"""Consignment — consignors, intake, consigned stock, statements, payouts.

Release 2j:
* every consignor is backed by a supplier (VAT status + documents live there);
* two pricing models per lot (percent of retail before VAT, or a fixed supplier
  price) — see consignment_calc.py;
* dues carry their breakdown (retail gross/net, supplier net/VAT);
* customer returns reverse dues (routers/returns.py);
* a period statement per consignor (opening balance, movements, closing balance,
  stock movement per item) and payouts that record the supplier's document.
"""
import re
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

import consignment_calc as cc
from names import norm_name
from database import (get_db, Consignor, ConsignmentIntake, ConsignmentItem,
                      ConsignmentLedger, Supplier, SupplierDocument, Product)
from routers.auth import get_current_user, User
from routers.suppliers import supplier_compliance, supplier_vat_number, REGISTRATION_TYPES
from perms import require_perm

router = APIRouter()   # mounted at /api/consignment

PAYOUT_DOC_TYPES = {
    "tax_invoice": "فاتورة ضريبية من المورّد",
    "simplified": "فاتورة ضريبية مبسطة",
    "receipt": "سند قبض / إيصال (مورّد غير مسجل)",
}
ENTRY_LABELS = {"accrual": "بيع", "reversal": "مرتجع عميل", "payout": "دفعة للمورّد",
                "return": "إرجاع للمورّد"}
_LOCAL_DATE = ("((cl.created_at AT TIME ZONE current_setting('TimeZone')) "
               "AT TIME ZONE 'Asia/Riyadh')::date")


# ---------- schemas ----------
class ConsignorCreate(BaseModel):
    name: str | None = None                  # defaults to the linked supplier's name
    phone: str | None = None
    email: str | None = None
    supplier_id: int | None = None           # link an existing supplier, or …
    vat_registered: bool = False             # … create one with these details
    vat_number: str | None = None
    registration_type: str = "cr"
    default_pricing_model: str = cc.PERCENT
    default_commission_percent: float = 0.0
    return_period_days: int | None = None
    payout_terms: str | None = None
    odoo_name: str | None = None


class ConsignorUpdate(BaseModel):
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    vat_registered: bool | None = None
    vat_number: str | None = None
    registration_type: str | None = None
    default_pricing_model: str | None = None
    default_commission_percent: float | None = None
    return_period_days: int | None = None
    payout_terms: str | None = None
    is_active: bool | None = None
    odoo_name: str | None = None


class IntakeLine(BaseModel):
    product_id: int | None = None      # existing product (resale consignment)
    item_name: str | None = None       # OR a new standalone consigned item
    qty: float
    unit_price: float                  # retail price, VAT inclusive
    pricing_model: str | None = None   # inherits the consignor default when omitted
    commission_percent: float | None = None   # percent model: the shop's share
    supplier_price: float | None = None       # fixed model: per unit, before supplier VAT
    barcode: str | None = None


class IntakeCreate(BaseModel):
    consignor_id: int
    note: str | None = None
    lines: list[IntakeLine]


class PayoutCreate(BaseModel):
    consignor_id: int
    amount: float
    note: str | None = None
    doc_type: str | None = None
    doc_number: str | None = None
    doc_date: date | None = None


# ---------- helpers ----------
def _consignor_or_404(db, cid):
    c = db.query(Consignor).filter(Consignor.id == cid).first()
    if not c:
        raise HTTPException(status_code=404, detail="المورد/المودِع غير موجود")
    return c


def _supplier(db, c: Consignor) -> Supplier | None:
    return db.query(Supplier).filter(Supplier.id == c.supplier_id).first() if c.supplier_id else None


def _duplicate_consignor(db, name: str | None, exclude_id: int | None = None):
    key = norm_name(name)
    for c in db.query(Consignor).all():
        if c.id != exclude_id and key and (norm_name(c.name) == key or norm_name(c.odoo_name) == key):
            return c
    return None


def _check_model(model: str | None):
    if model is not None and model not in cc.MODELS:
        raise HTTPException(status_code=400, detail="طريقة التسعير غير صحيحة")


def _set_vat(db, sup: Supplier, vat_registered: bool | None, vat_number: str | None,
             registration_type: str | None):
    if registration_type is not None:
        if registration_type not in REGISTRATION_TYPES:
            raise HTTPException(status_code=400, detail="نوع التسجيل غير صحيح")
        sup.registration_type = registration_type
    if vat_registered is not None:
        sup.vat_registered = vat_registered
    if vat_number is not None and vat_number.strip():
        n = vat_number.strip().replace(" ", "")
        if not re.fullmatch(r"3\d{13}3", n):
            raise HTTPException(status_code=400, detail="الرقم الضريبي: 15 رقماً يبدأ وينتهي بالرقم 3")
        doc = (db.query(SupplierDocument)
               .filter(SupplierDocument.supplier_id == sup.id, SupplierDocument.doc_type == "vat").first())
        if doc is None:
            doc = SupplierDocument(supplier_id=sup.id, doc_type="vat")
            db.add(doc)
        if doc.number != n:
            doc.number, doc.is_verified = n, False
    if sup.vat_registered and not (vat_number or supplier_vat_number(sup) or "").strip():
        # a registered supplier without its number can't issue us a valid tax invoice
        raise HTTPException(status_code=400, detail="أدخل الرقم الضريبي للمورّد المسجّل في الضريبة")


def _c_dict(db, c):
    sup = _supplier(db, c)
    comp = supplier_compliance(sup) if sup else None
    return {"id": c.id, "name": c.name, "phone": c.phone, "email": c.email,
            "supplier_id": c.supplier_id, "is_active": c.is_active,
            "supplier_name": sup.name if sup else None,
            "vat_registered": bool(sup and sup.vat_registered),
            "vat_number": supplier_vat_number(sup) if sup else None,
            "registration_type": (sup.registration_type if sup else None),
            "documents_complete": bool(comp and comp["is_compliant"]),
            "missing_documents": [d["label"] for d in (comp["documents"] if comp else []) if not d["ok"]],
            "default_pricing_model": c.default_pricing_model or cc.PERCENT,
            "default_commission_percent": c.default_commission_percent,
            "odoo_name": c.odoo_name,
            "return_period_days": c.return_period_days, "payout_terms": c.payout_terms}


def _lot_dict(db, ci: ConsignmentItem, prod=None, con=None):
    prod = prod or db.query(Product).filter(Product.id == ci.product_id).first()
    con = con or db.query(Consignor).filter(Consignor.id == ci.consignor_id).first()
    model = ci.pricing_model or cc.PERCENT
    return {"id": ci.id, "consignor_id": ci.consignor_id,
            "consignor_name": con.name if con else None,
            "product_id": ci.product_id, "product_name": prod.name if prod else None,
            "barcode": ci.barcode, "qty_received": float(ci.qty_received or 0),
            "qty_remaining": float(ci.qty_remaining), "returned_qty": float(ci.returned_qty or 0),
            "unit_price": ci.unit_price, "pricing_model": model,
            "pricing_label": cc.MODELS.get(model), "commission_percent": ci.commission_percent,
            "supplier_price": ci.supplier_price,
            "supplier_unit_net": float(cc.supplier_unit_net(model, ci.unit_price, ci.commission_percent or 0,
                                                            ci.supplier_price)),
            "status": ci.status,
            "received_at": ci.created_at.isoformat() if ci.created_at else None}


# ---------- consignors ----------
@router.get("/consignors")
def list_consignors(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(Consignor).order_by(Consignor.name).all()
    return [_c_dict(db, c) for c in rows]


@router.post("/consignors")
def create_consignor(req: ConsignorCreate, db: Session = Depends(get_db),
                     user: User = Depends(require_perm("consignment"))):
    name = (req.name or "").strip()
    if not name and req.supplier_id is not None:
        linked = db.query(Supplier).filter(Supplier.id == req.supplier_id).first()
        name = linked.name if linked else ""
    if not name:
        raise HTTPException(status_code=400, detail="الاسم مطلوب")
    dup = _duplicate_consignor(db, name)
    if dup is not None:
        raise HTTPException(status_code=409, detail=f"يوجد مورّد أمانات بهذا الاسم: «{dup.name}» — استخدم «تعديل»")
    _check_model(req.default_pricing_model)
    if not (0 <= (req.default_commission_percent or 0) <= 100):
        raise HTTPException(status_code=400, detail="نسبة العمولة يجب أن تكون بين 0 و 100")
    if req.supplier_id is None:
        # a supplier file with the same name already exists: link it instead of a second one
        same = next((x for x in db.query(Supplier).all() if norm_name(x.name) == norm_name(name)), None)
        if same is not None:
            req.supplier_id = same.id
    if req.supplier_id is not None:
        sup = db.query(Supplier).filter(Supplier.id == req.supplier_id).first()
        if not sup:
            raise HTTPException(status_code=400, detail="المورّد غير موجود")
        taken = db.query(Consignor).filter(Consignor.supplier_id == sup.id).first()
        if taken is not None:
            raise HTTPException(status_code=409, detail=f"هذا المورّد مرتبط بمورّد أمانات آخر: «{taken.name}»")
        if "vat_registered" in req.model_fields_set or req.vat_number:
            _set_vat(db, sup, req.vat_registered if "vat_registered" in req.model_fields_set else None,
                     req.vat_number, req.registration_type if "registration_type" in req.model_fields_set else None)
    else:
        sup = Supplier(name=name, is_active=True, vat_registered=False, registration_type="cr")
        db.add(sup)
        db.flush()
        _set_vat(db, sup, req.vat_registered, req.vat_number, req.registration_type)
    c = Consignor(name=name, phone=req.phone, email=req.email, supplier_id=sup.id,
                  default_pricing_model=req.default_pricing_model,
                  default_commission_percent=req.default_commission_percent or 0,
                  return_period_days=req.return_period_days, payout_terms=req.payout_terms,
                  odoo_name=(req.odoo_name or "").strip()[:200] or None)
    db.add(c); db.commit(); db.refresh(c)
    return _c_dict(db, c)


@router.put("/consignors/{cid}")
def update_consignor(cid: int, req: ConsignorUpdate, db: Session = Depends(get_db),
                     user: User = Depends(require_perm("consignment"))):
    c = _consignor_or_404(db, cid)
    data = req.model_dump(exclude_unset=True)
    for key in ("name", "odoo_name"):
        if data.get(key):
            dup = _duplicate_consignor(db, data[key], exclude_id=c.id)
            if dup is not None:
                raise HTTPException(status_code=409, detail=f"يوجد مورّد أمانات بهذا الاسم: «{dup.name}»")
    _check_model(data.get("default_pricing_model"))
    if data.get("default_commission_percent") is not None and not (0 <= data["default_commission_percent"] <= 100):
        raise HTTPException(status_code=400, detail="نسبة العمولة يجب أن تكون بين 0 و 100")
    vat_keys = {k: data.pop(k) for k in ("vat_registered", "vat_number", "registration_type") if k in data}
    if vat_keys:
        sup = _supplier(db, c)
        if sup is None:
            sup = Supplier(name=c.name, is_active=True)
            db.add(sup); db.flush()
            c.supplier_id = sup.id
        _set_vat(db, sup, vat_keys.get("vat_registered"), vat_keys.get("vat_number"),
                 vat_keys.get("registration_type"))
    if "odoo_name" in data:
        data["odoo_name"] = (data["odoo_name"] or "").strip()[:200] or None
    for f, v in data.items():
        if v is None and f in ("default_pricing_model", "default_commission_percent", "name"):
            continue
        setattr(c, f, v)
    db.commit(); db.refresh(c)
    return _c_dict(db, c)


@router.delete("/consignors/{cid}")
def delete_consignor(cid: int, db: Session = Depends(get_db),
                     user: User = Depends(require_perm("consignment"))):
    """Delete a consignor that never had goods or movements (e.g. a duplicate)."""
    c = _consignor_or_404(db, cid)
    used = (db.query(ConsignmentItem).filter(ConsignmentItem.consignor_id == cid).first() is not None
            or db.query(ConsignmentLedger).filter(ConsignmentLedger.consignor_id == cid).first() is not None)
    if used:
        raise HTTPException(status_code=409, detail="لا يمكن حذف مورّد له أصناف أو حركات — أوقفه بدلاً من ذلك")
    db.query(ConsignmentIntake).filter(ConsignmentIntake.consignor_id == cid).delete()
    db.delete(c)
    db.commit()
    return {"ok": True}


# ---------- intake ----------
@router.post("/intake")
def create_intake(req: IntakeCreate, db: Session = Depends(get_db),
                  user: User = Depends(require_perm("consignment"))):
    consignor = _consignor_or_404(db, req.consignor_id)
    if not req.lines:
        raise HTTPException(status_code=400, detail="أضف صنفاً واحداً على الأقل")
    intake = ConsignmentIntake(consignor_id=req.consignor_id, note=req.note)
    db.add(intake); db.flush()
    created, warnings = [], []
    for n, ln in enumerate(req.lines, start=1):
        if ln.qty <= 0:
            raise HTTPException(status_code=400, detail="الكمية يجب أن تكون أكبر من صفر")
        if ln.unit_price <= 0:
            raise HTTPException(status_code=400, detail=f"السطر {n}: سعر البيع يجب أن يكون أكبر من صفر")
        model = ln.pricing_model or consignor.default_pricing_model or cc.PERCENT
        _check_model(model)
        commission, supplier_price = 0.0, None
        if model == cc.PERCENT:
            commission = (ln.commission_percent if ln.commission_percent is not None
                          else (consignor.default_commission_percent or 0))
            if not (0 <= commission <= 100):
                raise HTTPException(status_code=400, detail="نسبة العمولة يجب أن تكون بين 0 و 100")
        else:
            if ln.supplier_price is None or ln.supplier_price < 0:
                raise HTTPException(status_code=400,
                                    detail=f"السطر {n}: أدخل سعر المورّد للوحدة (قبل الضريبة)")
            supplier_price = round(ln.supplier_price, 2)
            retail_net = float(cc.q2(cc.d(ln.unit_price) / cc.d("1.15")))
            if supplier_price >= retail_net:
                warnings.append(f"السطر {n}: سعر المورّد ({supplier_price:.2f}) لا يقل عن سعر البيع قبل الضريبة "
                                f"({retail_net:.2f}) — لا يبقى هامش للمتجر")
        # resolve the product: existing (resale) OR a new standalone consigned item
        pid = ln.product_id
        if pid:
            if not db.query(Product).filter(Product.id == pid).first():
                raise HTTPException(status_code=404, detail=f"المنتج رقم {pid} غير موجود")
        elif ln.item_name and ln.item_name.strip():
            prod = Product(name=ln.item_name.strip(), price=ln.unit_price,
                           cost_price=supplier_price or 0, stock=0, is_active=True, is_consignment=True)
            db.add(prod); db.flush()
            pid = prod.id
        else:
            raise HTTPException(status_code=400, detail="اختر صنفاً موجوداً أو اكتب اسم صنف جديد")
        ci = ConsignmentItem(intake_id=intake.id, consignor_id=req.consignor_id,
                             product_id=pid, qty_received=ln.qty, qty_remaining=ln.qty,
                             unit_price=ln.unit_price, commission_percent=commission,
                             pricing_model=model, supplier_price=supplier_price,
                             barcode=(ln.barcode.strip() if ln.barcode else None), status="active")
        db.add(ci); db.flush()
        if not ci.barcode:
            ci.barcode = f"CN{ci.id:08d}"     # auto scannable SKU
        created.append(ci)
    db.commit()
    return {"intake_id": intake.id, "warnings": warnings,
            "items": [{"id": c.id, "barcode": c.barcode} for c in created]}


@router.get("/stock")
def consigned_stock(consignor_id: int | None = None, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Consigned lots still on hand (qty_remaining > 0)."""
    q = db.query(ConsignmentItem).filter(ConsignmentItem.qty_remaining > 0,
                                         ConsignmentItem.status == "active")
    if consignor_id is not None:
        q = q.filter(ConsignmentItem.consignor_id == consignor_id)
    return [_lot_dict(db, ci) for ci in q.order_by(ConsignmentItem.id.desc()).all()]


@router.get("/lookup")
def lookup(code: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Resolve a scanned barcode to a consigned lot (for POS scan-to-sell)."""
    ci = db.query(ConsignmentItem).filter(
        ConsignmentItem.barcode == code.strip(),
        ConsignmentItem.status == "active",
        ConsignmentItem.qty_remaining > 0).first()
    if not ci:
        raise HTTPException(status_code=404, detail="لا يوجد صنف أمانة بهذا الباركود")
    return _lot_dict(db, ci)


class ReturnRequest(BaseModel):
    consignment_item_id: int
    qty: float
    note: str | None = None


@router.post("/return")
def return_to_consignor(req: ReturnRequest, db: Session = Depends(get_db),
                        user: User = Depends(require_perm("consignment"))):
    """Return unsold consigned goods to the consignor (removes them from sellable stock)."""
    ci = db.query(ConsignmentItem).filter(ConsignmentItem.id == req.consignment_item_id).first()
    if not ci:
        raise HTTPException(status_code=404, detail="صنف الأمانة غير موجود")
    if req.qty <= 0 or round(req.qty, 3) > round(float(ci.qty_remaining), 3):
        raise HTTPException(status_code=400, detail="كمية الإرجاع غير صالحة")
    ci.qty_remaining = round(float(ci.qty_remaining) - req.qty, 3)
    ci.returned_qty = round(float(ci.returned_qty or 0) + req.qty, 3)
    if round(float(ci.qty_remaining), 3) <= 0:
        ci.status = "returned"
    prod = db.query(Product).filter(Product.id == ci.product_id).first()
    db.add(ConsignmentLedger(consignor_id=ci.consignor_id, entry_type="return",
                             consignment_item_id=ci.id, amount=0, qty=req.qty,
                             note=req.note or f"إرجاع {req.qty:g} × {prod.name if prod else ''}"))
    db.commit()
    return {"id": ci.id, "qty_remaining": float(ci.qty_remaining), "status": ci.status}


@router.get("/aging")
def aging(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Consigned items past their consignor's return window (due for return)."""
    rows = db.query(ConsignmentItem).filter(
        ConsignmentItem.qty_remaining > 0, ConsignmentItem.status == "active").all()
    out = []
    now = datetime.utcnow()
    for ci in rows:
        con = db.query(Consignor).filter(Consignor.id == ci.consignor_id).first()
        rpd = con.return_period_days if con else None
        days = (now - ci.created_at).days if ci.created_at else 0
        if rpd is not None and days >= rpd:
            prod = db.query(Product).filter(Product.id == ci.product_id).first()
            out.append({"id": ci.id, "consignor_id": ci.consignor_id,
                        "consignor_name": con.name if con else None,
                        "product_name": prod.name if prod else None,
                        "qty_remaining": float(ci.qty_remaining),
                        "days_on_hand": days, "return_period_days": rpd})
    return out


# ---------- statement ----------
def _parse_day(v: str | None, label: str) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{label}: صيغة التاريخ YYYY-MM-DD")


def _f(v) -> float:
    return round(float(v or 0), 2)


@router.get("/consignors/{cid}/statement")
def statement(cid: int, date_from: str | None = Query(None), date_to: str | None = Query(None),
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Supplier statement for a period (Riyadh days, inclusive). Without dates: everything."""
    c = _consignor_or_404(db, cid)
    d_from = _parse_day(date_from, "من")
    d_to = _parse_day(date_to, "إلى")
    if d_from and d_to and d_to < d_from:
        raise HTTPException(status_code=400, detail="تاريخ النهاية قبل تاريخ البداية")

    opening = 0.0
    if d_from:
        opening = _f(db.execute(text(
            f"SELECT COALESCE(SUM(amount),0) FROM consignment_ledger cl "
            f"WHERE cl.consignor_id = :c AND {_LOCAL_DATE} < :f"), {"c": cid, "f": d_from}).scalar())

    cond, params = ["cl.consignor_id = :c"], {"c": cid}
    if d_from:
        cond.append(f"{_LOCAL_DATE} >= :f"); params["f"] = d_from
    if d_to:
        cond.append(f"{_LOCAL_DATE} <= :t"); params["t"] = d_to
    rows = db.execute(text(f"""
        SELECT cl.*, {_LOCAL_DATE} AS local_date, s.invoice_number, r.credit_note_number,
               p.name AS product_name, ci.barcode
        FROM consignment_ledger cl
        LEFT JOIN sales s ON s.id = cl.sale_id
        LEFT JOIN returns r ON r.id = cl.return_id
        LEFT JOIN consignment_items ci ON ci.id = cl.consignment_item_id
        LEFT JOIN products p ON p.id = ci.product_id
        WHERE {' AND '.join(cond)}
        ORDER BY cl.created_at, cl.id""").bindparams(**params)).mappings().all()

    entries, tot = [], {k: 0.0 for k in ("qty_sold", "retail_gross", "retail_net", "supplier_net",
                                         "supplier_vat", "due", "paid", "qty_returned_by_customers",
                                         "qty_returned_to_supplier")}
    for r in rows:
        t = r["entry_type"]
        entries.append({
            "id": r["id"], "date": r["local_date"].isoformat() if r["local_date"] else None,
            "type": t, "type_label": ENTRY_LABELS.get(t, t),
            "document": r["invoice_number"] if t == "accrual" else r["credit_note_number"] if t == "reversal"
            else r["doc_number"],
            "doc_type": r["doc_type"], "doc_type_label": PAYOUT_DOC_TYPES.get(r["doc_type"]),
            "product_name": r["product_name"], "barcode": r["barcode"],
            "qty": float(r["qty"]) if r["qty"] is not None else None,
            "retail_gross": r["retail_gross"], "retail_net": r["retail_net"],
            "supplier_net": r["supplier_net"], "supplier_vat": r["supplier_vat"],
            "amount": _f(r["amount"]), "note": r["note"],
        })
        if t in ("accrual", "reversal"):
            for k in ("retail_gross", "retail_net", "supplier_net", "supplier_vat"):
                tot[k] += float(r[k] or 0)
            tot["due"] += float(r["amount"] or 0)
            if t == "accrual":
                tot["qty_sold"] += float(r["qty"] or 0)
            else:
                tot["qty_returned_by_customers"] += -float(r["qty"] or 0)
        elif t == "payout":
            tot["paid"] += -float(r["amount"] or 0)
        elif t == "return":
            tot["qty_returned_to_supplier"] += float(r["qty"] or 0)
    tot = {k: round(v, 3 if k.startswith("qty") else 2) for k, v in tot.items()}
    tot["shop_margin"] = round(tot["retail_net"] - tot["supplier_net"], 2)
    closing = round(opening + tot["due"] - tot["paid"], 2)

    # stock movement per lot (received in the period, sold/returned in the period, on hand now)
    lots = db.query(ConsignmentItem).filter(ConsignmentItem.consignor_id == cid).order_by(ConsignmentItem.id).all()
    per_lot = {r_["consignment_item_id"]: r_ for r_ in db.execute(text(f"""
        SELECT cl.consignment_item_id,
               COALESCE(SUM(CASE WHEN cl.entry_type='accrual' THEN cl.qty END),0) AS sold,
               COALESCE(-SUM(CASE WHEN cl.entry_type='reversal' THEN cl.qty END),0) AS cust_returned,
               COALESCE(SUM(CASE WHEN cl.entry_type='return' THEN cl.qty END),0) AS to_supplier
        FROM consignment_ledger cl WHERE {' AND '.join(cond)} AND cl.consignment_item_id IS NOT NULL
        GROUP BY cl.consignment_item_id""").bindparams(**params)).mappings().all()}
    recv_days = dict(db.execute(text(
        "SELECT ci.id, ((ci.created_at AT TIME ZONE current_setting('TimeZone')) "
        "AT TIME ZONE 'Asia/Riyadh')::date FROM consignment_items ci WHERE ci.consignor_id = :c"),
        {"c": cid}).all())
    stock = []
    for ci in lots:
        recv_day = recv_days.get(ci.id)
        in_period = recv_day is None or ((not d_from or recv_day >= d_from) and (not d_to or recv_day <= d_to))
        received = float(ci.qty_received or 0) if in_period else 0.0
        m = per_lot.get(ci.id)
        if not (received or m or float(ci.qty_remaining or 0)):
            continue
        lot = _lot_dict(db, ci, con=c)
        lot.update(received_in_period=received,
                   sold_in_period=float(m["sold"]) if m else 0.0,
                   customer_returns_in_period=float(m["cust_returned"]) if m else 0.0,
                   returned_to_supplier_in_period=float(m["to_supplier"]) if m else 0.0)
        stock.append(lot)

    paid_all = sum(-e["amount"] for e in entries if e["type"] == "payout")
    return {
        "consignor": _c_dict(db, c),
        "date_from": d_from.isoformat() if d_from else None,
        "date_to": d_to.isoformat() if d_to else None,
        "opening_balance": opening, "totals": tot, "closing_balance": closing,
        "entries": entries, "stock": stock,
        "payout_doc_types": [{"key": k, "label": v} for k, v in PAYOUT_DOC_TYPES.items()],
        # kept for older screens
        "consignor_id": cid, "accrued": tot["due"], "paid": round(paid_all, 2), "balance": closing,
    }


@router.post("/payout")
def create_payout(req: PayoutCreate, db: Session = Depends(get_db),
                  user: User = Depends(require_perm("consignment"))):
    c = _consignor_or_404(db, req.consignor_id)
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="المبلغ يجب أن يكون أكبر من صفر")
    if req.doc_type is not None and req.doc_type not in PAYOUT_DOC_TYPES:
        raise HTTPException(status_code=400, detail="نوع مستند المورّد غير صحيح")
    sup = _supplier(db, c)
    warning = None
    if sup and sup.vat_registered and req.doc_type != "tax_invoice":
        warning = ("المورّد مسجّل في الضريبة: اطلب منه فاتورة ضريبية باسم المنشأة ورقمها الضريبي "
                   "لاسترداد ضريبة المدخلات")
    entry = ConsignmentLedger(consignor_id=req.consignor_id, entry_type="payout",
                              amount=-abs(round(req.amount, 2)), note=req.note,
                              doc_type=req.doc_type, doc_number=(req.doc_number or "").strip() or None,
                              doc_date=req.doc_date)
    db.add(entry); db.commit(); db.refresh(entry)
    return {"id": entry.id, "consignor_id": req.consignor_id, "amount": entry.amount, "warning": warning}


# ---------- report ----------
@router.get("/report")
def report(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Per-consignor: on-hand value (retail and supplier cost), accrued, paid, balance."""
    consignors = db.query(Consignor).order_by(Consignor.name).all()
    out = []
    for c in consignors:
        on_hand = cost = 0.0
        for ci in db.query(ConsignmentItem).filter(ConsignmentItem.consignor_id == c.id,
                                                   ConsignmentItem.qty_remaining > 0).all():
            qty = float(ci.qty_remaining)
            on_hand += qty * float(ci.unit_price or 0)
            cost += qty * float(cc.supplier_unit_net(ci.pricing_model or cc.PERCENT, ci.unit_price,
                                                     ci.commission_percent or 0, ci.supplier_price))
        sums = db.execute(text(
            "SELECT COALESCE(SUM(CASE WHEN entry_type IN ('accrual','reversal') THEN amount END),0) AS due, "
            "COALESCE(-SUM(CASE WHEN entry_type='payout' THEN amount END),0) AS paid "
            "FROM consignment_ledger WHERE consignor_id=:c"), {"c": c.id}).mappings().first()
        sup = _supplier(db, c)
        out.append({"consignor_id": c.id, "name": c.name,
                    "vat_registered": bool(sup and sup.vat_registered),
                    "default_pricing_model": c.default_pricing_model or cc.PERCENT,
                    "on_hand_value": round(on_hand, 2), "on_hand_supplier_value": round(cost, 2),
                    "accrued": round(float(sums["due"]), 2), "paid": round(float(sums["paid"]), 2),
                    "balance": round(float(sums["due"]) - float(sums["paid"]), 2)})
    return out


# ---------- import from Odoo (release 2m) ----------
class ImportCommit(BaseModel):
    rows: list[dict]
    price_includes_vat: bool = False
    qty_source: str = "file"
    fixed_qty: float = 1
    supplier_price_source: str = "cost"
    default_consignor_id: int | None = None
    vendor_map: dict[str, int | None] = {}
    create_missing_vendors: bool = False
    new_vendor_model: str = cc.PERCENT
    new_vendor_commission: float = 0
    skip_invalid: bool = True


@router.post("/import/preview")
async def import_preview(file: UploadFile = File(...), mapping: str | None = Form(None),
                         db: Session = Depends(get_db), user: User = Depends(require_perm("consignment"))):
    import json
    import consignment_import as ci_
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="حجم الملف أكبر من 10 ميجابايت")
    if not (data[:4] == b"PK\x03\x04" or (file.filename or "").lower().endswith((".csv", ".txt"))):
        raise HTTPException(status_code=400, detail="الصيغ المدعومة: Excel (XLSX) أو CSV")
    m = None
    if mapping:
        try:
            m = {k: (int(v) if v is not None and v != "" else None) for k, v in json.loads(mapping).items()}
        except (ValueError, AttributeError):
            raise HTTPException(status_code=400, detail="ربط الأعمدة غير صحيح")
    return ci_.preview(db, data, file.filename or "", m)


@router.post("/import/commit")
def import_commit(req: ImportCommit, db: Session = Depends(get_db),
                  user: User = Depends(require_perm("consignment"))):
    import consignment_import as ci_
    from tenant_audit import tenant_audit
    out = ci_.commit(db, req.rows, req.model_dump(exclude={"rows"}))
    tenant_audit(db, user, "consignment.import",
                 detail=f"imported {out['imported']}, skipped {len(out['skipped'])}, "
                        f"new vendors {len(out['created_vendors'])}")
    return out


# ===================================================================== 2o: selling-price changes

class PriceChange(BaseModel):
    unit_price: float                       # new retail price, VAT inclusive
    supplier_price: float | None = None     # fixed model only, before supplier VAT
    note: str | None = None


@router.put("/items/{item_id}/price")
def change_lot_price(item_id: int, req: PriceChange, db: Session = Depends(get_db),
                     user: User = Depends(require_perm("consignment"))):
    import consignment_prices as cp
    from tenant_audit import tenant_audit
    ci = (db.query(ConsignmentItem).filter(ConsignmentItem.id == item_id).with_for_update().first())
    if ci is None:
        raise HTTPException(status_code=404, detail="الدفعة غير موجودة")
    res = cp.apply_change(db, ci, req.unit_price, req.supplier_price, source="manual", user=user, note=req.note)
    if res is None:
        return {"changed": False}
    tenant_audit(db, user, "consignment.price",
                 detail=f"lot {ci.id}: {res['old_price']:.2f} -> {res['new_price']:.2f}")
    db.commit()
    return {"changed": True, **res, "lot": _lot_dict(db, ci)}


@router.get("/items/{item_id}/price-history")
def lot_price_history(item_id: int, db: Session = Depends(get_db),
                      user: User = Depends(require_perm("consignment"))):
    from database import ConsignmentPriceChange
    names = {r[0]: r[1] for r in db.execute(text("SELECT id, full_name FROM users")).all()}
    rows = (db.query(ConsignmentPriceChange).filter(ConsignmentPriceChange.consignment_item_id == item_id)
            .order_by(ConsignmentPriceChange.id.desc()).all())
    return [{"at": r.created_at.isoformat() if r.created_at else None, "by": names.get(r.changed_by),
             "source": r.source, "old_price": r.old_unit_price, "new_price": r.new_unit_price,
             "old_supplier_price": r.old_supplier_price, "new_supplier_price": r.new_supplier_price,
             "qty_remaining": r.qty_remaining, "note": r.note} for r in rows]


@router.post("/prices/preview")
async def prices_preview(file: UploadFile = File(...), mapping: str | None = Form(None),
                         options: str | None = Form(None), db: Session = Depends(get_db),
                         user: User = Depends(require_perm("consignment"))):
    """Read an Odoo product export and show old → new prices of the consigned lots on hand."""
    import json
    import consignment_prices as cp
    parsed = await import_preview(file=file, mapping=mapping, db=db, user=user)
    try:
        opts = json.loads(options) if options else {}
    except ValueError:
        raise HTTPException(status_code=400, detail="خيارات غير صحيحة")
    if "price" not in parsed["mapping"]:
        raise HTTPException(status_code=400, detail="لم يُعثر على عمود سعر البيع — اختر الأعمدة يدوياً")
    return {**{k: parsed[k] for k in ("headers", "mapping", "fields", "rows", "skipped_group_rows")},
            **cp.plan(db, parsed["rows"], opts)}


class PricesCommit(BaseModel):
    rows: list[dict]
    price_includes_vat: bool = False
    update_supplier_price: bool = False
    supplier_price_source: str = "cost"
    lot_ids: list[int] | None = None


@router.post("/prices/commit")
def prices_commit(req: PricesCommit, db: Session = Depends(get_db),
                  user: User = Depends(require_perm("consignment"))):
    import consignment_prices as cp
    from tenant_audit import tenant_audit
    if len(req.rows) > 5000:
        raise HTTPException(status_code=400, detail="الحد الأقصى 5000 صف")
    out = cp.commit(db, req.rows, req.model_dump(exclude={"rows", "lot_ids"}), user, req.lot_ids)
    tenant_audit(db, user, "consignment.prices_odoo", detail=f"applied {out['applied']}")
    db.commit()
    return out
