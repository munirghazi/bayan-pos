"""Release 2k — report signed simplified documents to ZATCA (invoices/reporting/single).

Simplified invoices and their credit notes must be reported within 24 hours. Each
document in zatca_documents with status pending / failed is sent with its EGS unit's
production CSID, in chain order (unit, ICV):

    HTTP 200 REPORTED                 -> reported
    HTTP 202 (reported with warnings) -> warning   (accepted; fix the cause for next time)
    HTTP 400 NOT_REPORTED / errors    -> rejected  (needs attention — not retried)
    network error / 401 / 429 / 5xx   -> failed    (retried on the next run)

Run per tenant (RLS): from the screen («إرسال الآن»), or for every tenant with
`manage.py zatca-report` — run every 5 minutes by the bayan-zatca-report systemd timer
(release 2l). Developer-sandbox documents are reported too but never raise alerts.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

import zatca_onboarding as zo


def _verdict(r) -> str:
    if r.status == 200:
        return "reported"
    if r.status == 202:
        return "warning"
    if r.status == 400:
        return "rejected"
    return "failed"


_NEXT = """
    SELECT d.id, d.egs_id, d.environment, d.uuid, d.invoice_hash, d.signed_xml, d.number
    FROM zatca_documents d
    WHERE d.id <> ALL(CAST(:done AS integer[]))
      AND (d.status = 'pending'
           OR (d.status = 'failed' AND (:force OR d.last_attempt_at IS NULL
               OR d.last_attempt_at < now() - make_interval(mins => LEAST(60, power(2, LEAST(d.attempts, 6))::int)))))
    ORDER BY d.egs_id, d.icv
    LIMIT 1
    FOR UPDATE SKIP LOCKED"""


def report_pending(db: Session, limit: int = 200, force: bool = False, client_factory=None) -> dict:
    """Report this tenant's unreported documents, one at a time, in chain order.

    * each document is row-locked (SKIP LOCKED) while it is sent, so the timer and a
      «إرسال الآن» click never send the same document twice;
    * a failed document waits 2, 4, 8 … 60 minutes before the next automatic try
      (force=True — the button — ignores the wait);
    * commits after every document.
    """
    factory = client_factory or zo.client_factory
    clients, creds = {}, {}
    out = {"reported": 0, "warning": 0, "rejected": 0, "failed": 0, "items": []}
    done: list[int] = []                      # each document is tried at most once per run
    # The tenant pin is a session GUC: a pooled session may hand back a different
    # connection after each commit, so re-pin before every document.
    tenant = db.execute(text("SELECT current_setting('app.current_tenant', true)")).scalar() or ""
    for _ in range(limit):
        db.execute(text("SELECT set_config('app.current_tenant', :t, false)"), {"t": tenant})
        d = db.execute(text(_NEXT), {"force": force, "done": done}).mappings().first()
        if d is None:
            break
        done.append(d["id"])
        if d["egs_id"] not in creds:
            pcsid_enc = db.execute(text("SELECT pcsid_enc FROM zatca_egs WHERE id = :i"),
                                   {"i": d["egs_id"]}).scalar()
            creds[d["egs_id"]] = zo.decrypt_json(pcsid_enc)
        pcsid = creds[d["egs_id"]]
        if not pcsid:
            verdict, payload = "failed", {"error": "certificate unreadable"}
        else:
            client = clients.setdefault(d["environment"], factory(d["environment"]))
            r = client.report(d["signed_xml"].encode("utf-8"), d["invoice_hash"], str(d["uuid"]), pcsid)
            verdict = _verdict(r)
            m = r.messages()
            payload = {"http": r.status,
                       "status": r.data.get("reportingStatus") or (r.data.get("validationResults") or {}).get("status"),
                       "errors": m["errorMessages"], "warnings": m["warningMessages"]}
            if not r.data and r.text:
                payload["body"] = r.text[:500]
        now = datetime.now(timezone.utc)
        db.execute(text("""
            UPDATE zatca_documents SET status = :s, attempts = attempts + 1, last_attempt_at = :now,
                   reported_at = CASE WHEN :s IN ('reported','warning') THEN :now ELSE reported_at END,
                   last_response = CAST(:resp AS jsonb)
            WHERE id = :i"""),
            {"s": verdict, "now": now, "resp": json.dumps(payload, ensure_ascii=False), "i": d["id"]})
        db.commit()
        out[verdict] += 1
        payload["zatca_status"] = payload.pop("status", None)
        out["items"].append({"number": d["number"], **payload, "status": verdict})
        if verdict == "failed" and not force:
            break          # the gateway is down / refusing: stop here, the timer comes back later
    return out


def retry(db: Session, doc_id: int) -> dict:
    """Queue a rejected / failed document again — the SAME signed file (it can't change)."""
    row = db.execute(text("SELECT status FROM zatca_documents WHERE id = :i"), {"i": doc_id}).first()
    if row is None:
        return {"ok": False, "reason": "not_found"}
    if row[0] not in ("rejected", "failed"):
        return {"ok": False, "reason": "not_retryable"}
    db.execute(text("UPDATE zatca_documents SET status = 'pending' WHERE id = :i"), {"i": doc_id})
    db.commit()
    return {"ok": True}


OVERDUE_HOURS = 12


def alerts(db: Session) -> dict:
    """What needs the admin's attention (developer-sandbox documents never count)."""
    r = db.execute(text(f"""
        SELECT
          count(*) FILTER (WHERE status IN ('pending','failed')
                           AND created_at < now() - interval '{OVERDUE_HOURS} hours') AS overdue,
          count(*) FILTER (WHERE status IN ('pending','failed')) AS waiting,
          count(*) FILTER (WHERE status = 'rejected') AS rejected,
          min(created_at) FILTER (WHERE status IN ('pending','failed')) AS oldest
        FROM zatca_documents WHERE environment <> 'sandbox'""")).mappings().first()
    expiring = db.execute(text("""
        SELECT r.name, e.cert_expires_at FROM zatca_egs e JOIN registers r ON r.id = e.register_id
        WHERE e.status = 'active' AND e.environment <> 'sandbox'
          AND e.cert_expires_at < now() + interval '30 days' ORDER BY e.cert_expires_at""")).all()
    oldest = r["oldest"]
    age_h = round((datetime.now(timezone.utc) - oldest).total_seconds() / 3600, 1) if oldest else None
    out = {"overdue": int(r["overdue"]), "waiting": int(r["waiting"]), "rejected": int(r["rejected"]),
           "oldest_waiting_hours": age_h,
           "expiring_certificates": [{"register": n, "expires_at": e.isoformat()} for n, e in expiring]}
    out["any"] = bool(out["overdue"] or out["rejected"] or out["expiring_certificates"])
    return out


def recent(db: Session, limit: int = 100, status: str | None = None,
           include_sandbox: bool = False) -> list[dict]:
    q = """SELECT d.id, d.doc_kind, d.number, d.icv, d.environment, d.status, d.attempts, d.total, d.vat,
                  d.created_at, d.reported_at, d.last_response, r.name AS register_name
           FROM zatca_documents d LEFT JOIN registers r ON r.id = d.register_id WHERE true"""
    params = {"lim": limit}
    if status:
        q += " AND d.status = :st"
        params["st"] = status
    if not include_sandbox:
        q += " AND d.environment <> 'sandbox'"
    q += " ORDER BY d.id DESC LIMIT :lim"
    rows = db.execute(text(q), params).mappings().all()
    return [{**dict(r), "total": float(r["total"]), "vat": float(r["vat"]),
             "created_at": r["created_at"].isoformat() if r["created_at"] else None,
             "reported_at": r["reported_at"].isoformat() if r["reported_at"] else None} for r in rows]
