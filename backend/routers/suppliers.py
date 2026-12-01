import re
import os
import shutil
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import get_db, Supplier, SupplierDocument
from routers.auth import get_current_user, require_admin, User
from perms import require_perm
from names import norm_name

router = APIRouter()

UPLOADS_DIR = "uploads"
DOC_EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".webp"}

# Documents a vendor may hold. Which are REQUIRED depends on the vendor (release 2j):
#   registration: CR (company / establishment), freelance certificate, or none (individual)
#   VAT certificate: only when the vendor is VAT-registered
#   national address: always
ALL_DOCS = ["cr", "freelance", "vat", "national_address"]
REQUIRED_DOCS = ALL_DOCS          # kept for imports; use required_docs(supplier)
DOC_LABELS = {
    "cr": "السجل التجاري",
    "freelance": "وثيقة العمل الحر",
    "vat": "الشهادة الضريبية",
    "national_address": "العنوان الوطني",
}
REGISTRATION_TYPES = {"cr": "سجل تجاري", "freelance": "وثيقة عمل حر", "individual": "فرد / أسرة منتجة (بدون سجل)"}


def required_docs(supplier: Supplier) -> list[str]:
    docs = []
    reg = getattr(supplier, "registration_type", None) or "cr"
    if reg in ("cr", "freelance"):
        docs.append(reg)
    if getattr(supplier, "vat_registered", False):
        docs.append("vat")
    docs.append("national_address")
    return docs


def supplier_vat_number(supplier: Supplier) -> str | None:
    for d in supplier.documents:
        if d.doc_type == "vat" and d.number:
            return d.number
    return None
EXPIRING_SOON_DAYS = 30


# ===================== Compliance (reused by the PO gate later) =====================

def _doc_line(doc: SupplierDocument) -> dict:
    today = date.today()
    expired = doc.expiry_date is not None and doc.expiry_date < today
    expiring_soon = (doc.expiry_date is not None and not expired
                     and doc.expiry_date <= today + timedelta(days=EXPIRING_SOON_DAYS))
    ok = bool(doc.is_verified) and not expired
    return {
        "doc_type": doc.doc_type,
        "label": DOC_LABELS.get(doc.doc_type, doc.doc_type),
        "present": True,
        "number": doc.number,
        "issue_date": doc.issue_date,
        "expiry_date": doc.expiry_date,
        "is_verified": doc.is_verified,
        "expired": expired,
        "expiring_soon": expiring_soon,
        "ok": ok,
        "file_url": doc.file_url,
    }


def supplier_compliance(supplier: Supplier) -> dict:
    """A supplier is compliant when every required doc exists, is verified, and
    is not expired. Returns per-doc detail plus overall pass/fail."""
    docs = {d.doc_type: d for d in supplier.documents}
    lines, missing, expiring = [], [], []
    all_ok = True
    for t in required_docs(supplier):
        d = docs.get(t)
        if not d:
            all_ok = False
            missing.append(t)
            lines.append({
                "doc_type": t, "label": DOC_LABELS[t], "present": False,
                "number": None, "issue_date": None, "expiry_date": None,
                "is_verified": False, "expired": False, "expiring_soon": False,
                "ok": False, "file_url": None,
            })
            continue
        line = _doc_line(d)
        if not line["ok"]:
            all_ok = False
        if line["expiring_soon"]:
            expiring.append(t)
        lines.append(line)
    return {"is_compliant": all_ok, "documents": lines,
            "missing": missing, "expiring_soon": expiring}


def require_compliant(db: Session, supplier_id: int) -> Supplier:
    """Guard used by purchasing (P5.4): raise 400 if the supplier can't be issued a PO."""
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="المورّد غير موجود")
    comp = supplier_compliance(sup)
    if not comp["is_compliant"]:
        missing = "، ".join(DOC_LABELS[t] for t in comp["missing"]) or "مستندات غير صالحة"
        raise HTTPException(status_code=400,
                            detail=f"لا يمكن التعامل مع المورّد: مستندات ناقصة أو غير صالحة ({missing})")
    return sup


# ===================== Schemas =====================

class SupplierCreate(BaseModel):
    name: str
    iban: str | None = None
    payment_terms: str | None = None
    vat_registered: bool = False
    registration_type: str = "cr"


class SupplierUpdate(BaseModel):
    name: str | None = None
    iban: str | None = None
    payment_terms: str | None = None
    is_active: bool | None = None
    vat_registered: bool | None = None
    registration_type: str | None = None


def _no_duplicate(db, name: str, exclude_id: int | None = None):
    key = norm_name(name)
    if not key:
        raise HTTPException(status_code=400, detail="أدخل اسم المورّد")
    for s in db.query(Supplier).all():
        if s.id != exclude_id and norm_name(s.name) == key:
            raise HTTPException(status_code=409, detail=(
                f"يوجد مورّد بهذا الاسم: «{s.name}»" + ("" if s.is_active else " (في الأرشيف — استعده بدلاً من ذلك)")))


def _check_registration_type(value):
    if value is not None and value not in REGISTRATION_TYPES:
        raise HTTPException(status_code=400, detail="نوع التسجيل غير صحيح")


class DocumentUpsert(BaseModel):
    doc_type: str
    number: str | None = None
    issue_date: date | None = None
    expiry_date: date | None = None


def _vat_fields(sup: Supplier) -> dict:
    reg = sup.registration_type or "cr"
    return {"vat_registered": bool(sup.vat_registered), "vat_number": supplier_vat_number(sup),
            "registration_type": reg, "registration_type_label": REGISTRATION_TYPES.get(reg, reg)}


def _supplier_summary(sup: Supplier) -> dict:
    return {
        "id": sup.id, "name": sup.name, "iban": sup.iban,
        "payment_terms": sup.payment_terms, "is_active": sup.is_active,
        "is_compliant": supplier_compliance(sup)["is_compliant"],
        **_vat_fields(sup),
    }


def _supplier_detail(sup: Supplier) -> dict:
    return {
        "id": sup.id, "name": sup.name, "iban": sup.iban,
        "payment_terms": sup.payment_terms, "is_active": sup.is_active,
        "compliance": supplier_compliance(sup),
        **_vat_fields(sup),
    }


# ===================== Supplier CRUD =====================

@router.get("/")
def list_suppliers(q: str | None = None, archived: bool = False, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    query = db.query(Supplier).filter(Supplier.is_active == (not archived))
    if q:
        query = query.filter(or_(Supplier.name.ilike(f"%{q}%"), Supplier.iban.ilike(f"%{q}%")))
    return [_supplier_summary(s) for s in query.order_by(Supplier.name).all()]


@router.post("/")
def create_supplier(req: SupplierCreate, db: Session = Depends(get_db),
                    user: User = Depends(require_perm("suppliers"))):
    _check_registration_type(req.registration_type)
    _no_duplicate(db, req.name)
    sup = Supplier(name=req.name, iban=req.iban, payment_terms=req.payment_terms,
                   vat_registered=req.vat_registered, registration_type=req.registration_type)
    db.add(sup)
    db.commit()
    db.refresh(sup)
    return _supplier_detail(sup)


@router.get("/{supplier_id}")
def get_supplier(supplier_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="المورّد غير موجود")
    return _supplier_detail(sup)


@router.put("/{supplier_id}")
def update_supplier(supplier_id: int, req: SupplierUpdate, db: Session = Depends(get_db),
                    user: User = Depends(require_perm("suppliers"))):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="المورّد غير موجود")
    data = req.model_dump(exclude_unset=True)
    _check_registration_type(data.get("registration_type"))
    if data.get("name"):
        _no_duplicate(db, data["name"], exclude_id=sup.id)
    for field, value in data.items():
        if value is None and field in ("vat_registered", "registration_type"):
            continue
        setattr(sup, field, value)
    db.commit()
    db.refresh(sup)
    return _supplier_detail(sup)


@router.delete("/{supplier_id}")
def delete_supplier(supplier_id: int, db: Session = Depends(get_db),
                    user: User = Depends(require_perm("suppliers"))):
    """Permanent delete only without purchase orders / products / consignors."""
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="المورّد غير موجود")
    u = supplier_usage(db, sup)
    if not u["deletable"]:
        raise HTTPException(status_code=409, detail=(
            "لا يمكن حذف مورّد له تعاملات: " + u["summary"] + ". يمكنك أرشفته بدلاً من ذلك."))
    db.delete(sup)
    db.commit()
    return {"message": "تم حذف المورّد نهائياً"}


def supplier_usage(db: Session, sup: Supplier) -> dict:
    from sqlalchemy import text as _t
    q = lambda sql: db.execute(_t(sql), {"s": sup.id}).scalar() or 0   # noqa: E731
    counts = {
        "purchase_orders": q("SELECT count(*) FROM purchase_orders WHERE supplier_id = :s"),
        "open_purchase_orders": q("SELECT count(*) FROM purchase_orders WHERE supplier_id = :s "
                                  "AND status NOT IN ('cancelled','received','closed')"),
        "products": q("SELECT count(*) FROM products WHERE default_supplier_id = :s"),
        "consignors": q("SELECT count(*) FROM consignors WHERE supplier_id = :s"),
    }
    labels = {"purchase_orders": "أوامر شراء", "products": "منتجات مرتبطة به", "consignors": "مودِعو أمانات"}
    parts = [f"{labels[k]} ({counts[k]})" for k in labels if counts[k]]
    blockers = [f"له {counts['open_purchase_orders']} أمر شراء مفتوح — أكمله أو ألغه أولاً"] if counts["open_purchase_orders"] else []
    return {"counts": counts, "summary": "، ".join(parts) or "لا يوجد",
            "deletable": not (counts["purchase_orders"] or counts["products"] or counts["consignors"]),
            "archivable": not blockers, "archive_blockers": blockers, "is_active": bool(sup.is_active)}


@router.get("/{supplier_id}/usage")
def get_supplier_usage(supplier_id: int, db: Session = Depends(get_db),
                       user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    return supplier_usage(db, sup)


@router.post("/{supplier_id}/archive")
def archive_supplier(supplier_id: int, db: Session = Depends(get_db),
                     user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    u = supplier_usage(db, sup)
    if not u["archivable"]:
        raise HTTPException(status_code=409, detail="لا يمكن أرشفة المورّد: " + "؛ ".join(u["archive_blockers"]))
    sup.is_active = False
    db.commit()
    return {"message": "تمت أرشفة المورّد — يبقى سجله وتعاملاته، ويمكن استعادته"}


@router.post("/{supplier_id}/restore")
def restore_supplier(supplier_id: int, db: Session = Depends(get_db),
                     user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    sup.is_active = True
    db.commit()
    return {"message": "تمت استعادة المورّد"}


@router.get("/{supplier_id}/compliance")
def get_compliance(supplier_id: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="المورّد غير موجود")
    return supplier_compliance(sup)


# ===================== Documents =====================

def _get_supplier(db, supplier_id) -> Supplier:
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="المورّد غير موجود")
    return sup


# Format checks only. Nothing here proves the document is real: an admin approves
# after comparing the number with the uploaded copy (official lookup e.g. Wathq = later).
_DOC_FORMATS = {
    "cr": (re.compile(r"^\d{10}$"), "رقم السجل التجاري: 10 أرقام"),
    "vat": (re.compile(r"^3\d{13}3$"), "الرقم الضريبي: 15 رقماً يبدأ وينتهي بالرقم 3"),
    "national_address": (re.compile(r"^[A-Z]{4}\d{4}$"), "العنوان المختصر: 4 حروف إنجليزية ثم 4 أرقام (مثال: RRRD2929)"),
}


def _check_doc_number(doc_type: str, number: str | None) -> str | None:
    n = (number or "").strip().replace(" ", "")
    if not n:
        return None
    if doc_type == "national_address":
        n = n.upper()
    rule = _DOC_FORMATS.get(doc_type)
    if rule and not rule[0].match(n):
        raise HTTPException(status_code=400, detail=rule[1])
    return n


def _upsert_doc(db, sup, doc_type) -> SupplierDocument:
    if doc_type not in ALL_DOCS:
        raise HTTPException(status_code=400, detail="نوع المستند غير صحيح")
    doc = (db.query(SupplierDocument)
           .filter(SupplierDocument.supplier_id == sup.id,
                   SupplierDocument.doc_type == doc_type).first())
    if not doc:
        doc = SupplierDocument(supplier_id=sup.id, doc_type=doc_type)
        db.add(doc)
    return doc


@router.put("/{supplier_id}/document")
def upsert_document(supplier_id: int, req: DocumentUpsert, db: Session = Depends(get_db),
                    user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    number = _check_doc_number(req.doc_type, req.number)
    if req.issue_date and req.issue_date > date.today():
        raise HTTPException(status_code=400, detail="تاريخ الإصدار لا يمكن أن يكون في المستقبل")
    if req.issue_date and req.expiry_date and req.expiry_date <= req.issue_date:
        raise HTTPException(status_code=400, detail="تاريخ الانتهاء يجب أن يكون بعد تاريخ الإصدار")
    doc = _upsert_doc(db, sup, req.doc_type)
    doc.number = number
    doc.issue_date = req.issue_date
    doc.expiry_date = req.expiry_date
    doc.is_verified = False  # any change requires re-verification
    db.commit()
    db.refresh(sup)
    return _supplier_detail(sup)


@router.post("/{supplier_id}/document/upload")
async def upload_document(supplier_id: int, doc_type: str = Form(...),
                          file: UploadFile = File(...), db: Session = Depends(get_db),
                          user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    from upload_guard import IMAGE_OR_PDF, read_checked
    data, ext = await read_checked(file, IMAGE_OR_PDF, 10 * 1024 * 1024)
    doc = _upsert_doc(db, sup, doc_type)

    folder = os.path.join(UPLOADS_DIR, f"tenant_{user.tenant_id}", "suppliers", str(sup.id))
    os.makedirs(folder, exist_ok=True)
    filename = f"{doc_type}_{uuid.uuid4().hex}{ext}"
    with open(os.path.join(folder, filename), "wb") as buffer:
        buffer.write(data)

    doc.file_url = f"/uploads/tenant_{user.tenant_id}/suppliers/{sup.id}/{filename}"
    doc.is_verified = False
    db.commit()
    db.refresh(sup)
    return _supplier_detail(sup)


@router.put("/{supplier_id}/document/{doc_type}/verify")
def verify_document(supplier_id: int, doc_type: str, db: Session = Depends(get_db),
                    user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    doc = (db.query(SupplierDocument)
           .filter(SupplierDocument.supplier_id == sup.id,
                   SupplierDocument.doc_type == doc_type).first())
    if not doc:
        raise HTTPException(status_code=404, detail="المستند غير موجود")
    # Approval = a person compared the number with the uploaded copy. Both must exist.
    if not (doc.number or "").strip():
        raise HTTPException(status_code=400, detail="أدخل رقم المستند قبل الاعتماد")
    if not doc.file_url:
        raise HTTPException(status_code=400, detail="ارفع صورة المستند قبل الاعتماد")
    doc.is_verified = True
    db.commit()
    db.refresh(sup)
    return _supplier_detail(sup)


@router.delete("/{supplier_id}/document/{doc_type}")
def delete_document(supplier_id: int, doc_type: str, db: Session = Depends(get_db),
                    user: User = Depends(require_perm("suppliers"))):
    sup = _get_supplier(db, supplier_id)
    doc = (db.query(SupplierDocument)
           .filter(SupplierDocument.supplier_id == sup.id,
                   SupplierDocument.doc_type == doc_type).first())
    if not doc:
        raise HTTPException(status_code=404, detail="المستند غير موجود")
    db.delete(doc)
    db.commit()
    db.refresh(sup)
    return _supplier_detail(sup)
