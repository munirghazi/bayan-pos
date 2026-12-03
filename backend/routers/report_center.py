"""Reports centre API (release 2n) — mounted at /api/reports/center.

Each report category has its own permission (sales / inventory / finance); cost and margin
columns also need the finance permission. Exports are rendered on the server (Excel and PDF
on the tenant's letterhead), so scheduled e-mails look exactly like a download.
"""
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

import mailer
import report_export as rx
import report_schedules as rs
import reports_center as rc
from database import get_db, ReportSchedule
from routers.auth import get_current_user, User

router = APIRouter()


def _any_reports(user: User = Depends(get_current_user)) -> User:
    if not any(rc.can_category(user, c) for c in rc.CATEGORIES):
        raise HTTPException(status_code=403, detail="ليست لديك صلاحية التقارير")
    return user


@router.get("/catalog")
def catalog(user: User = Depends(_any_reports)):
    return {"categories": rc.catalog(user), "email_enabled": mailer.enabled(),
            "periods": rs.PERIODS, "frequencies": rs.FREQUENCIES, "weekdays": rs.WEEKDAYS,
            "formats": rs.FORMATS, "can_cost": rc._can_cost(user)}


@router.get("/options")
def options(db: Session = Depends(get_db), user: User = Depends(_any_reports)):
    def rows(sql):
        return [{"id": r[0], "name": r[1]} for r in db.execute(text(sql)).all()]
    return {"locations": rows("SELECT id, name FROM locations WHERE is_active ORDER BY id"),
            "categories": rows("SELECT id, name FROM categories ORDER BY name"),
            "consignors": rows("SELECT id, name FROM consignors ORDER BY name")}


def _query(request: Request) -> dict:
    return {k: v for k, v in request.query_params.items() if k != "format"}


@router.get("/run/{key}")
def run_report(key: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    return rc.run(db, user, key, _query(request))


@router.get("/export/{key}")
def export_report(key: str, request: Request, format: str = "xlsx", db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    if format not in ("xlsx", "pdf"):
        raise HTTPException(status_code=400, detail="الصيغة xlsx أو pdf")
    report = rc.run(db, user, key, _query(request))
    data, mime, name = rx.render(report, rx.brand(db), format)
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename=\"report.{format}\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store"})


# ===================================================================== schedules

class ScheduleIn(BaseModel):
    name: str | None = None
    report_key: str
    params: dict = {}
    period: str = "yesterday"
    frequency: str
    weekday: int | None = None
    month_day: int | None = None
    send_hour: int = 7
    formats: str = "pdf"
    recipients: list[str] = []
    is_active: bool = True


def _visible(user, s) -> bool:
    cat = rc.REPORTS.get(s.report_key, (None, None))[1]
    return bool(cat) and rc.can_category(user, cat)


def _get(db, sid, user) -> ReportSchedule:
    s = db.query(ReportSchedule).filter(ReportSchedule.id == sid).first()
    if s is None or not _visible(user, s):
        raise HTTPException(status_code=404, detail="الجدولة غير موجودة")
    return s


@router.get("/schedules")
def list_schedules(db: Session = Depends(get_db), user: User = Depends(_any_reports)):
    rows = db.query(ReportSchedule).order_by(ReportSchedule.id).all()
    names = {r[0]: r[1] for r in db.execute(text("SELECT id, full_name FROM users")).all()}
    return [{**rs.out(s), "created_by_name": names.get(s.created_by)} for s in rows if _visible(user, s)]


@router.post("/schedules")
def create_schedule(req: ScheduleIn, db: Session = Depends(get_db), user: User = Depends(_any_reports)):
    data = rs.validate(req.model_dump(), user)
    s = ReportSchedule(**data, created_by=user.id)
    s.next_run_at = rs.next_run(s, datetime.now(timezone.utc))
    db.add(s)
    db.commit()
    db.refresh(s)
    return rs.out(s)


@router.put("/schedules/{sid}")
def update_schedule(sid: int, req: ScheduleIn, db: Session = Depends(get_db),
                    user: User = Depends(_any_reports)):
    s = _get(db, sid, user)
    data = rs.validate(req.model_dump(), user)
    for k, v in data.items():
        setattr(s, k, v)
    s.created_by = user.id               # runs with the permissions of whoever saved it last
    s.next_run_at = rs.next_run(s, datetime.now(timezone.utc))
    if s.is_active:
        s.last_error = None if s.last_status == "skipped" else s.last_error
    db.commit()
    db.refresh(s)
    return rs.out(s)


@router.delete("/schedules/{sid}")
def delete_schedule(sid: int, db: Session = Depends(get_db), user: User = Depends(_any_reports)):
    s = _get(db, sid, user)
    db.delete(s)
    db.commit()
    return {"deleted": True}


@router.post("/schedules/{sid}/send-now")
def send_now(sid: int, db: Session = Depends(get_db), user: User = Depends(_any_reports)):
    s = _get(db, sid, user)
    if not mailer.enabled():
        raise HTTPException(status_code=400, detail="لم يتم إعداد البريد (SMTP) في الخادم")
    keep_next = s.next_run_at
    ok, err = rs.send(db, s)
    s.next_run_at = keep_next if s.is_active else s.next_run_at   # a manual send keeps the schedule
    db.commit()
    if not ok:
        raise HTTPException(status_code=502, detail=err or "تعذّر الإرسال")
    return {"sent": True, "to": s.recipients}
