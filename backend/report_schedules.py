"""Scheduled reports (release 2n): a report e-mailed daily / weekly / monthly.

* The schedule runs as the user who created it, with that user's report permissions at
  run time: a user who lost the permission (or was disabled) stops the schedule.
* `period` picks the dates relative to the run day (Riyadh), e.g. yesterday or last month.
* The runner (`manage.py send-reports`, systemd timer every 15 minutes) sends every due
  schedule of every tenant and moves `next_run_at` forward; a failure is kept on the row.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from database import ReportSchedule, User
import reports_center as rc

PERIODS = {
    "today": "اليوم",
    "yesterday": "أمس",
    "last_7_days": "آخر 7 أيام",
    "last_week": "الأسبوع الماضي (السبت–الجمعة)",
    "month_to_date": "الشهر الحالي حتى اليوم",
    "last_month": "الشهر الماضي",
}
FREQUENCIES = {"daily": "يومي", "weekly": "أسبوعي", "monthly": "شهري"}
WEEKDAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]   # Python weekday()
FORMATS = {"pdf": "PDF", "xlsx": "Excel", "both": "PDF + Excel"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_RECIPIENTS = 10


def period_dates(period: str, run_day: date) -> tuple[date, date]:
    if period == "today":
        return run_day, run_day
    if period == "yesterday":
        y = run_day - timedelta(days=1)
        return y, y
    if period == "last_7_days":
        return run_day - timedelta(days=7), run_day - timedelta(days=1)
    if period == "last_week":                          # Saudi week: Saturday … Friday
        last_friday = run_day - timedelta(days=(run_day.weekday() - 4) % 7 or 7)
        return last_friday - timedelta(days=6), last_friday
    if period == "month_to_date":
        return run_day.replace(day=1), run_day
    if period == "last_month":
        end = run_day.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    raise ValueError(period)


def next_run(s, after: datetime) -> datetime:
    """First run time strictly after `after` (aware), in UTC."""
    local = after.astimezone(rc.KSA)
    day = local.date()
    for _ in range(0, 400):
        ok = (s.frequency == "daily"
              or (s.frequency == "weekly" and day.weekday() == (s.weekday if s.weekday is not None else 6))
              or (s.frequency == "monthly" and day.day == (s.month_day or 1)))
        if ok:
            at = datetime(day.year, day.month, day.day, int(s.send_hour or 0), tzinfo=rc.KSA)
            if at > local:
                return at.astimezone(timezone.utc)
        day += timedelta(days=1)
    raise RuntimeError("no next run")


def validate(data: dict, user) -> dict:
    from fastapi import HTTPException
    key = data.get("report_key")
    if key not in rc.REPORTS:
        raise HTTPException(status_code=400, detail="اختر التقرير")
    if not rc.can_category(user, rc.REPORTS[key][1]):
        raise HTTPException(status_code=403, detail="ليست لديك صلاحية هذا التقرير")
    name = (data.get("name") or "").strip() or rc.REPORTS[key][2]
    if data.get("frequency") not in FREQUENCIES:
        raise HTTPException(status_code=400, detail="اختر التكرار")
    if data.get("period", "yesterday") not in PERIODS:
        raise HTTPException(status_code=400, detail="اختر الفترة")
    if data.get("formats", "pdf") not in FORMATS:
        raise HTTPException(status_code=400, detail="اختر صيغة الملف")
    hour = data.get("send_hour", 7)
    if not isinstance(hour, int) or not 0 <= hour <= 23:
        raise HTTPException(status_code=400, detail="ساعة الإرسال غير صحيحة")
    wd = data.get("weekday")
    md = data.get("month_day")
    if data["frequency"] == "weekly" and (wd is None or not 0 <= int(wd) <= 6):
        raise HTTPException(status_code=400, detail="اختر يوم الإرسال")
    if data["frequency"] == "monthly" and (md is None or not 1 <= int(md) <= 28):
        raise HTTPException(status_code=400, detail="يوم الشهر من 1 إلى 28")
    recips = []
    for r in data.get("recipients") or []:
        r = (r or "").strip().lower()
        if not r:
            continue
        if not EMAIL_RE.match(r):
            raise HTTPException(status_code=400, detail=f"بريد غير صحيح: {r}")
        if r not in recips:
            recips.append(r)
    if not recips:
        raise HTTPException(status_code=400, detail="أضف بريداً واحداً على الأقل")
    if len(recips) > MAX_RECIPIENTS:
        raise HTTPException(status_code=400, detail=f"الحد الأقصى {MAX_RECIPIENTS} مستلمين")
    params = {k: v for k, v in (data.get("params") or {}).items()
              if k in ("location_id", "category_id", "consignor_id", "kind", "metric", "limit") and v not in (None, "")}
    rc.parse_params(params)                       # validates the filters
    return {"name": name[:120], "report_key": key, "params": params, "period": data.get("period", "yesterday"),
            "frequency": data["frequency"], "weekday": int(wd) if data["frequency"] == "weekly" else None,
            "month_day": int(md) if data["frequency"] == "monthly" else None, "send_hour": hour,
            "formats": data.get("formats", "pdf"), "recipients": recips,
            "is_active": bool(data.get("is_active", True))}


def describe(s) -> str:
    when = {"daily": "يومياً",
            "weekly": f"كل {WEEKDAYS[s.weekday if s.weekday is not None else 6]}",
            "monthly": f"يوم {s.month_day} من كل شهر"}[s.frequency]
    return f"{when} الساعة {s.send_hour:02d}:00 — {PERIODS.get(s.period, s.period)}"


def out(s) -> dict:
    code, cat, title, _f, _fn = rc.REPORTS.get(s.report_key, ("?", "", s.report_key, [], None))
    return {"id": s.id, "name": s.name, "report_key": s.report_key, "report_code": code,
            "report_title": title, "category": cat, "params": s.params or {}, "period": s.period,
            "frequency": s.frequency, "weekday": s.weekday, "month_day": s.month_day,
            "send_hour": s.send_hour, "formats": s.formats, "recipients": s.recipients or [],
            "is_active": s.is_active, "description": describe(s),
            "next_run_at": s.next_run_at.isoformat() if s.next_run_at else None,
            "last_run_at": s.last_run_at.isoformat() if s.last_run_at else None,
            "last_status": s.last_status, "last_error": s.last_error, "created_by": s.created_by}


def build_files(db, user, s, run_day: date) -> tuple[dict, list]:
    import report_export as rx
    d_from, d_to = period_dates(s.period, run_day)
    params = {**(s.params or {}), "date_from": d_from.isoformat(), "date_to": d_to.isoformat(),
              "as_of": d_to.isoformat()}
    report = rc.run(db, user, s.report_key, params)
    b = rx.brand(db)
    files = []
    for f in (["pdf", "xlsx"] if s.formats == "both" else [s.formats]):
        data, mime, name = rx.render(report, b, f)
        files.append((name, data, mime))
    return report, files


def send(db, s, now: datetime | None = None) -> tuple[bool, str | None]:
    """Build and e-mail one schedule. Returns (sent, error). Does not commit."""
    import mailer
    import report_export as rx
    now = now or datetime.now(timezone.utc)
    user = db.query(User).filter(User.id == s.created_by).first() if s.created_by else None
    try:
        if user is None or not user.is_active:
            raise PermissionError("منشئ الجدولة لم يعد نشطاً")
        if not rc.can_category(user, rc.REPORTS[s.report_key][1]):
            raise PermissionError("منشئ الجدولة لم تعد لديه صلاحية هذا التقرير")
        report, files = build_files(db, user, s, now.astimezone(rc.KSA).date())
        b = rx.brand(db)
        lines = [f"مرفق تقرير «{report['code']} {report['title']}».", "", *report.get("filters", []), ""]
        for x in report.get("summary") or []:
            lines.append(f"{x['label']}: {rx.fmt(x['value'], x['type'])}")
        lines += ["", f"هذه رسالة مجدولة ({describe(s)}). لإيقافها: التقارير ← التقارير المجدولة."]
        subject = f"{b['name']} — {report['title']} ({report['filters'][0] if report.get('filters') else ''})"
        plain = str.maketrans("", "", "\u2066\u2069")          # no bidi isolates in a mail subject
        mailer.send(s.recipients, subject.translate(plain), "\n".join(lines).translate(plain), files,
                    sender_name=b["name"] or None)
        s.last_status, s.last_error = "sent", None
        ok, err = True, None
    except PermissionError as e:
        s.last_status, s.last_error, s.is_active = "skipped", str(e), False
        ok, err = False, str(e)
    except Exception as e:  # noqa: BLE001 - kept on the row and shown in the app
        detail = getattr(e, "detail", None) or str(e)
        s.last_status, s.last_error = "failed", str(detail)[:500]
        ok, err = False, str(detail)
    s.last_run_at = now
    s.next_run_at = next_run(s, now)
    return ok, err


def run_due(db, now: datetime | None = None, repin=None) -> list[dict]:
    """Send every due schedule of the pinned tenant. `repin()` re-pins the tenant after each
    commit (a pooled connection loses the session setting)."""
    now = now or datetime.now(timezone.utc)
    ids = [r[0] for r in db.query(ReportSchedule.id)
           .filter(ReportSchedule.is_active == True, ReportSchedule.next_run_at <= now)  # noqa: E712
           .order_by(ReportSchedule.next_run_at, ReportSchedule.id).all()]
    results = []
    for sid in ids:
        if repin:
            repin()
        s = (db.query(ReportSchedule).filter(ReportSchedule.id == sid, ReportSchedule.is_active == True,  # noqa: E712
                                             ReportSchedule.next_run_at <= now)
             .with_for_update(skip_locked=True).first())
        if s is None:                     # another runner took it, or it changed meanwhile
            continue
        ok, err = send(db, s, now)
        results.append({"id": s.id, "name": s.name, "sent": ok, "error": err})
        db.commit()
    return results
