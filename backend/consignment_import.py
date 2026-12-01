"""Release 2m — import consignment goods from an Odoo 17 product export (XLSX or CSV).

Odoo: Inventory / Sales → Products → list view → select → Action → Export. Any of
these columns are recognised (English, Arabic, or the technical names of an
"import-compatible" export):

    name                     Name / الاسم
    default_code             Internal Reference / المرجع الداخلي
    barcode                  Barcode / الباركود
    list_price               Sales Price / سعر البيع
    standard_price           Cost / التكلفة
    qty_available            Quantity On Hand / الكمية في اليد / الكمية المتاحة
    categ_id                 Product Category / فئة المنتج
    seller_ids/partner_id    Vendors/Vendor / البائعون/البائع / المورد
    seller_ids/price         Vendors/Price / البائعون/السعر

One-to-many exports put a product's 2nd, 3rd … vendor on extra rows with an empty
name — those rows are folded into the product above (its first vendor is used).

Two steps: preview(file) -> normalised rows + detected mapping + problems (nothing is
written); commit(rows, options) -> consignors created if asked, one intake per
consignor, one consigned lot per row (barcode from Odoo, or CN… generated).
"""
from __future__ import annotations

import csv
import io
import re
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from sqlalchemy.orm import Session

import consignment_calc as cc
from names import norm_name
from database import Consignor, ConsignmentIntake, ConsignmentItem, Product, Supplier

MAX_ROWS = 5000
FIELDS = {
    "name": ["name", "product name", "الاسم", "اسم المنتج", "المنتج"],
    "ref": ["default_code", "internal reference", "المرجع الداخلي", "المرجع", "رمز المنتج"],
    "barcode": ["barcode", "الباركود", "باركود"],
    "price": ["list_price", "sales price", "sale price", "سعر البيع", "السعر"],
    "cost": ["standard_price", "cost", "التكلفة", "سعر التكلفة"],
    "qty": ["qty_available", "quantity on hand", "on hand", "الكمية في اليد", "الكمية المتاحة",
            "الكمية الفعلية", "الكمية"],
    "category": ["categ_id", "product category", "category", "فئة المنتج", "الفئة"],
    "vendor": ["seller_ids/partner_id", "seller_ids/name", "vendors/vendor", "vendors", "vendor",
               "البائعون/البائع", "البائعون/المورد", "المورد", "البائع", "المورّد"],
    "vendor_price": ["seller_ids/price", "vendors/price", "vendor price", "البائعون/السعر", "سعر المورد",
                     "سعر المورّد"],
}
LABELS = {"name": "الاسم", "ref": "المرجع الداخلي", "barcode": "الباركود", "price": "سعر البيع",
          "cost": "التكلفة", "qty": "الكمية", "category": "الفئة", "vendor": "المورّد",
          "vendor_price": "سعر المورّد"}
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "").strip().lower().replace("‏", "").replace("‎", ""))


def _num(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    s = str(v).translate(AR_DIGITS).replace(",", "").replace("SAR", "").replace("ر.س", "").strip()
    try:
        return Decimal(s) if s else None
    except InvalidOperation:
        return None


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)                    # Excel turns 6281234567890 into 6.28e12 floats
    return str(v).strip()


def read_table(data: bytes, filename: str) -> list[list]:
    name = (filename or "").lower()
    if data[:4] == b"PK\x03\x04" or name.endswith(".xlsx"):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise HTTPException(status_code=400, detail="تعذر قراءة ملف Excel — صدّره من أودو بصيغة XLSX أو CSV")
        ws = wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    for enc in ("utf-8-sig", "cp1256", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect)]


def detect(headers: list) -> dict:
    """field -> column index (first match)."""
    norm = [_norm(h) for h in headers]
    out = {}
    for field, names in FIELDS.items():
        for i, h in enumerate(norm):
            if h in names:
                out[field] = i
                break
    return out


def vendor_of_category(category: str) -> str:
    """«منتجات تحت التصريف - زركشات الفن» -> «زركشات الفن»; «All / Consignment / Lolwah» -> «Lolwah»."""
    c = category.split("/")[-1].strip()
    parts = re.split(r"\s+[-–—]\s+", c)
    return parts[-1].strip() if len(parts) > 1 else c


def preview(db: Session, data: bytes, filename: str, mapping: dict | None = None) -> dict:
    table = [r for r in read_table(data, filename) if any(_text(c) for c in r)]
    if len(table) < 2:
        raise HTTPException(status_code=400, detail="الملف فارغ أو بلا صف عناوين")
    headers = [_text(h) for h in table[0]]
    cols = {k: v for k, v in (mapping or detect(headers)).items() if v is not None and 0 <= int(v) < len(headers)}
    if "name" not in cols:
        raise HTTPException(status_code=400, detail="لم يُعثر على عمود اسم المنتج — اختر الأعمدة يدوياً")
    body = table[1:]
    if len(body) > MAX_ROWS:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى {MAX_ROWS} صف في الملف الواحد")

    def cell(r, f):
        i = cols.get(f)
        return r[int(i)] if i is not None and int(i) < len(r) else None

    categories = {_text(cell(r, "category")) for r in body} - {""}
    vendor_from_category = "vendor" not in cols and "category" in cols
    rows: list[dict] = []
    skipped_groups = 0
    for n, r in enumerate(body, start=2):
        name = _text(cell(r, "name"))
        vendor = _text(cell(r, "vendor"))
        category = _text(cell(r, "category"))
        # a grouped export ("Group By" in Odoo) adds a subtotal row per group: «<group> (8)»
        group = re.sub(r"\s*\(\d+\)\s*$", "", name)
        if name and group != name and not category and not _text(cell(r, "barcode")) \
                and (group in categories or not categories):
            skipped_groups += 1
            continue
        if vendor_from_category and category:
            vendor = vendor_of_category(category)
        if not name:
            if rows and vendor and not rows[-1]["vendor"]:       # extra vendor row of the product above
                rows[-1]["vendor"] = vendor
                rows[-1]["vendor_price"] = _num(cell(r, "vendor_price"))
            continue
        rows.append({"line": n, "name": name[:200], "ref": _text(cell(r, "ref"))[:60],
                     "barcode": re.sub(r"\s", "", _text(cell(r, "barcode")))[:40],
                     "price": _num(cell(r, "price")), "cost": _num(cell(r, "cost")),
                     "qty": _num(cell(r, "qty")), "category": _text(cell(r, "category"))[:100],
                     "vendor": vendor[:200], "vendor_price": _num(cell(r, "vendor_price"))})

    consignors = {}
    for c in db.query(Consignor).all():
        consignors[norm_name(c.name)] = c
        if c.odoo_name:
            consignors[norm_name(c.odoo_name)] = c          # the Odoo spelling wins
    vendors = sorted({r["vendor"] for r in rows if r["vendor"]})
    for r in rows:
        for k in ("price", "cost", "qty", "vendor_price"):
            r[k] = float(r[k]) if r[k] is not None else None
    return {
        "headers": headers,
        "mapping": {k: int(v) for k, v in cols.items()},
        "fields": [{"key": k, "label": v} for k, v in LABELS.items()],
        "rows": rows,
        "vendors": [{"name": v, "consignor_id": consignors[norm_name(v)].id if norm_name(v) in consignors else None,
                     "consignor_name": consignors[norm_name(v)].name if norm_name(v) in consignors else None,
                     "rows": sum(1 for r in rows if r["vendor"] == v)} for v in vendors],
        "rows_without_vendor": sum(1 for r in rows if not r["vendor"]),
        "vendor_from_category": vendor_from_category,
        "skipped_group_rows": skipped_groups,
    }


def _row_problems(r: dict, opts: dict, consignor: Consignor | None, seen: set, taken: set) -> list[str]:
    p = []
    if consignor is None:
        p.append("بلا مورّد")
    if not r.get("price") or r["price"] <= 0:
        p.append("لا سعر بيع")
    qty = r.get("qty") if opts.get("qty_source", "file") == "file" else opts.get("fixed_qty", 1)
    if not qty or qty <= 0:
        p.append("الكمية صفر")
    if consignor is not None and (consignor.default_pricing_model or cc.PERCENT) == cc.FIXED:
        sp = r.get("vendor_price") if opts.get("supplier_price_source") == "vendor_price" else r.get("cost")
        if sp is None or sp < 0:
            p.append("لا سعر للمورّد (سعر ثابت)")
    bc = r.get("barcode") or ""
    if bc:
        if bc in seen:
            p.append("باركود مكرر في الملف")
        elif bc in taken:
            p.append("الباركود مستخدم لصنف أمانة قائم")
    return p


def commit(db: Session, rows: list[dict], opts: dict) -> dict:
    """Create the intakes. opts: price_includes_vat (bool), qty_source ('file'|'fixed'), fixed_qty,
    supplier_price_source ('cost'|'vendor_price'), default_consignor_id, create_missing_vendors,
    new_vendor_model, new_vendor_commission, new_vendor_vat_registered, skip_invalid (bool)."""
    if not rows:
        raise HTTPException(status_code=400, detail="لا صفوف للاستيراد")
    if len(rows) > MAX_ROWS:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى {MAX_ROWS} صف")
    by_name, by_id = {}, {}
    for c in db.query(Consignor).all():
        by_id[c.id] = c
        by_name[norm_name(c.name)] = c
        if c.odoo_name:
            by_name[norm_name(c.odoo_name)] = c
    for vname, cid in (opts.get("vendor_map") or {}).items():      # file vendor -> existing consignor
        if cid and int(cid) in by_id:
            by_name[norm_name(vname)] = by_id[int(cid)]
            if vname.strip() != by_id[int(cid)].name.strip():
                by_id[int(cid)].odoo_name = vname.strip()[:200]    # remembered for the next import
    default = (db.query(Consignor).filter(Consignor.id == opts.get("default_consignor_id")).first()
               if opts.get("default_consignor_id") else None)

    created_vendors = []
    if opts.get("create_missing_vendors"):
        model = opts.get("new_vendor_model") or cc.PERCENT
        if model not in cc.MODELS:
            raise HTTPException(status_code=400, detail="طريقة التسعير غير صحيحة")
        commission = float(opts.get("new_vendor_commission") or 0)
        if not (0 <= commission <= 100):
            raise HTTPException(status_code=400, detail="نسبة العمولة يجب أن تكون بين 0 و 100")
        suppliers = {norm_name(x.name): x for x in db.query(Supplier).all()}
        linked = {c.supplier_id for c in by_id.values() if c.supplier_id}
        wanted = {}
        for r in rows:
            v = (r.get("vendor") or "").strip()
            if v and norm_name(v) not in by_name:
                wanted.setdefault(norm_name(v), v)            # one consignor per spelling variant
        for key, v in sorted(wanted.items()):
            sup = suppliers.get(key)
            if sup is None or sup.id in linked:
                sup = Supplier(name=v[:200], is_active=True, vat_registered=False, registration_type="cr")
                db.add(sup); db.flush()
            c = Consignor(name=v[:200], supplier_id=sup.id, default_pricing_model=model,
                          default_commission_percent=commission, odoo_name=v[:200])
            db.add(c); db.flush()
            by_name[key] = c
            created_vendors.append(v)

    taken = {b for (b,) in db.query(ConsignmentItem.barcode).filter(
        ConsignmentItem.status == "active", ConsignmentItem.barcode.isnot(None)).all()}
    products_by_barcode = {p.barcode: p for p in db.query(Product).filter(Product.barcode.isnot(None)).all()
                           if p.barcode}
    vat_factor = Decimal("1.15") if not opts.get("price_includes_vat") else Decimal("1")
    seen, plan, skipped = set(), {}, []
    for r in rows:
        consignor = by_name.get(norm_name(r.get("vendor"))) or default
        problems = _row_problems(r, opts, consignor, seen, taken)
        if problems:
            if not opts.get("skip_invalid"):
                raise HTTPException(status_code=400, detail=f"السطر {r.get('line')}: {'، '.join(problems)}")
            skipped.append({"line": r.get("line"), "name": r.get("name"), "problems": problems})
            continue
        if r.get("barcode"):
            seen.add(r["barcode"])
        plan.setdefault(consignor.id, (consignor, []))[1].append(r)

    items_out = []
    for consignor, lines in plan.values():
        intake = ConsignmentIntake(consignor_id=consignor.id, note=f"استيراد من أودو ({len(lines)} صنف)")
        db.add(intake); db.flush()
        model = consignor.default_pricing_model or cc.PERCENT
        for r in lines:
            qty = r["qty"] if opts.get("qty_source", "file") == "file" else float(opts.get("fixed_qty", 1))
            retail = float(cc.q2(Decimal(str(r["price"])) * vat_factor))
            sp = None
            if model == cc.FIXED:
                sp = r.get("vendor_price") if opts.get("supplier_price_source") == "vendor_price" else r.get("cost")
                sp = round(float(sp), 2)
            existing = products_by_barcode.get(r.get("barcode")) if r.get("barcode") else None
            if existing is not None:
                pid = existing.id
            else:
                prod = Product(name=r["name"], price=retail, cost_price=sp or 0, stock=0, is_active=True,
                               is_consignment=True)
                db.add(prod); db.flush()
                pid = prod.id
            ci = ConsignmentItem(intake_id=intake.id, consignor_id=consignor.id, product_id=pid,
                                 qty_received=qty, qty_remaining=qty, unit_price=retail,
                                 commission_percent=(consignor.default_commission_percent or 0) if model == cc.PERCENT else 0,
                                 pricing_model=model, supplier_price=sp,
                                 barcode=r.get("barcode") or None, status="active")
            db.add(ci); db.flush()
            if not ci.barcode:
                ci.barcode = f"CN{ci.id:08d}"
            items_out.append({"name": r["name"], "barcode": ci.barcode, "price": retail, "qty": qty,
                              "consignor": consignor.name})
    db.commit()
    return {"imported": len(items_out), "skipped": skipped, "created_vendors": created_vendors,
            "intakes": len(plan), "items": items_out}
