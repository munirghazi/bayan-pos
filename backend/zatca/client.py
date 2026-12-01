"""Fatoora gateway client (standard library only).

Endpoints (relative to the environment base URL):
    POST compliance                    CSR + OTP           -> compliance CSID (CCSID)
    POST compliance/invoices           signed sample docs  -> validation results
    POST production/csids              compliance_request_id -> production CSID (PCSID)
    POST invoices/reporting/single     signed simplified doc -> REPORTED / NOT_REPORTED
"""
from __future__ import annotations

import base64
import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass

from .constants import API_URLS


@dataclass
class Response:
    status: int
    data: dict
    text: str

    @property
    def ok(self) -> bool:
        return self.status in (200, 202)

    def messages(self) -> dict:
        vr = self.data.get("validationResults") or {}
        return {k: [f"{m.get('code')}: {m.get('message')}" for m in (vr.get(k) or [])]
                for k in ("errorMessages", "warningMessages", "infoMessages")}


class FatooraClient:
    def __init__(self, environment: str = "sandbox", timeout: int = 30):
        if environment not in API_URLS:
            raise ValueError(f"unknown environment {environment}")
        self.environment = environment
        self.base = API_URLS[environment]
        self.timeout = timeout

    @staticmethod
    def basic_auth(csid: dict) -> str:
        raw = f"{csid['binarySecurityToken']}:{csid['secret']}".encode()
        return "Basic " + base64.b64encode(raw).decode()

    def _post(self, path: str, body: dict, headers: dict | None = None) -> Response:
        h = {"Content-Type": "application/json", "Accept": "application/json",
             "Accept-Language": "en", "Accept-Version": "V2", **(headers or {})}
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ssl.create_default_context()) as r:
                text = r.read().decode("utf-8", "replace")
                status = r.status
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            status = e.code
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            # Network failure: the document's fate at ZATCA is unknown -> caller retries.
            return Response(0, {}, f"network error: {e}")
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError:
            data = {}
        return Response(status, data if isinstance(data, dict) else {"body": data}, text)

    def compliance_csid(self, csr_b64: str, otp: str) -> Response:
        return self._post("compliance", {"csr": csr_b64}, {"OTP": otp})

    def compliance_check(self, signed_xml: bytes, invoice_hash: str, uuid: str, ccsid: dict) -> Response:
        return self._post("compliance/invoices",
                          {"invoiceHash": invoice_hash, "uuid": uuid,
                           "invoice": base64.b64encode(signed_xml).decode()},
                          {"Authorization": self.basic_auth(ccsid)})

    def production_csid(self, compliance_request_id, ccsid: dict) -> Response:
        return self._post("production/csids", {"compliance_request_id": str(compliance_request_id)},
                          {"Authorization": self.basic_auth(ccsid)})

    def report(self, signed_xml: bytes, invoice_hash: str, uuid: str, pcsid: dict) -> Response:
        return self._post("invoices/reporting/single",
                          {"invoiceHash": invoice_hash, "uuid": uuid,
                           "invoice": base64.b64encode(signed_xml).decode()},
                          {"Authorization": self.basic_auth(pcsid), "Clearance-Status": "0"})
