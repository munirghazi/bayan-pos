"""Release 2k — report signed simplified documents to ZATCA (invoices/reporting/single).

Simplified invoices and their credit notes must be reported within 24 hours. Each
document in zatca_documents with status pending / failed is sent with its EGS unit's
production CSID, in chain order (unit, ICV):

    HTTP 200 REPORTED                 -> reported
    HTTP 202 (reported with warnings) -> warning   (accepted; fix the cause for next time)
    HTTP 400 NOT_REPORTED / errors    -> rejected  (needs attention — not retried)
    network error / 401 / 429 / 5xx   -> failed    (retried on the next run)

Run per tenant (RLS): from the screen («إرسال الآن»), or for every tenant with
`manage.py zatca-report` (release 2l adds the timer, the status screen and alerts).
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


def report_pending(db: Session, limit: int = 200, include_failed: bool = True,
                   client_factory=None) -> dict:
    """Report this tenant's unreported documents. Commits after every document."""
    statuses = ("pending", "failed") if include_failed else ("pending",)
    docs = db.execute(text("""
        SELECT d.id, d.egs_id, d.environment, d.uuid, d.invoice_hash, d.signed_xml, d.number
        FROM zatca_documents d
        WHERE d.status = ANY(:st)
        ORDER BY d.egs_id, d.icv LIMIT :lim"""), {"st": list(statuses), "lim": limit}).mappings().all()
    factory = client_factory or zo.client_factory
    clients, creds, out = {}, {}, {"reported": 0, "warning": 0, "rejected": 0, "failed": 0, "items": []}
    for d in docs:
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
        out["items"].append({"number": d["number"], "status": verdict, **payload})
    return out


def recent(db: Session, limit: int = 100, status: str | None = None) -> list[dict]:
    q = """SELECT d.id, d.doc_kind, d.number, d.icv, d.environment, d.status, d.attempts, d.total, d.vat,
                  d.created_at, d.reported_at, d.last_response, r.name AS register_name
           FROM zatca_documents d LEFT JOIN registers r ON r.id = d.register_id"""
    params = {"lim": limit}
    if status:
        q += " WHERE d.status = :st"
        params["st"] = status
    q += " ORDER BY d.id DESC LIMIT :lim"
    rows = db.execute(text(q), params).mappings().all()
    return [{**dict(r), "total": float(r["total"]), "vat": float(r["vat"]),
             "created_at": r["created_at"].isoformat() if r["created_at"] else None,
             "reported_at": r["reported_at"].isoformat() if r["reported_at"] else None} for r in rows]
