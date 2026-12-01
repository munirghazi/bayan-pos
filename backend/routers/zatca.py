"""Release 2i — «الربط مع منصة فاتورة»: seller readiness + per-register onboarding (admin only)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import zatca_onboarding as zo
from database import Register, get_db
from routers.auth import User, require_admin
from tenant_audit import tenant_audit

router = APIRouter()


class OnboardRequest(BaseModel):
    environment: str = Field(..., pattern="^(sandbox|simulation|production)$")
    otp: str | None = Field(None, max_length=12)


def _register(db: Session, register_id: int) -> Register:
    reg = db.query(Register).filter(Register.id == register_id).first()
    if reg is None:
        raise HTTPException(status_code=404, detail="الصندوق غير موجود")
    return reg


@router.get("/status")
def status(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    regs = db.query(Register).order_by(Register.location_id, Register.id).all()
    return {
        "seller": zo.seller_check(db),
        "environments": [{"key": k, "label": v} for k, v in zo.ENVIRONMENTS.items()],
        "registers": [{
            "id": r.id, "name": r.name, "is_active": r.is_active,
            "location_id": r.location_id,
            "location_name": r.location.name if r.location else None,
            "unit": zo.summary(zo.get_unit(db, r.id)),
        } for r in regs],
    }


@router.post("/registers/{register_id}/onboard")
def onboard(register_id: int, body: OnboardRequest, db: Session = Depends(get_db),
            user: User = Depends(require_admin)):
    reg = _register(db, register_id)
    try:
        result = zo.onboard(db, reg, body.environment, body.otp, user)
    except zo.OnboardingError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    tenant_audit(db, user, "zatca.onboard", target=f"register:{register_id}",
                 detail=f"{body.environment}: {'success' if result['success'] else 'failed'}"
                        + ("" if result["success"] else f" — {result['unit']['last_error'] or ''}")[:300])
    return result


@router.post("/registers/{register_id}/reset")
def reset(register_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    _register(db, register_id)
    try:
        zo.reset(db, register_id)
    except zo.OnboardingError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    tenant_audit(db, user, "zatca.reset", target=f"register:{register_id}")
    return {"ok": True}
