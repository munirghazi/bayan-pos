"""End-to-end check of the engine against ZATCA's developer-portal sandbox.

Run on the server (it needs internet access to gw-fatoora.zatca.gov.sa):

    sudo -u bayan /srv/bayan-venv/bin/python manage.py zatca-selftest

It uses ZATCA's public sandbox only (fixed OTP 123345, a test VAT number) —
no real taxpayer data, nothing is reported to production. Steps:

1. new secp256k1 key + CSR                -> compliance CSID
2. sign a simplified invoice, credit note and debit note (chained ICV/PIH),
   including a line whose rounding needs PayableRoundingAmount
   -> POST compliance/invoices, for each signing mode
3. production CSID, then report one invoice -> invoices/reporting/single

Prints ZATCA's verdict and every warning/error, so results can be pasted back.
"""
from __future__ import annotations

import base64
import json
import sys
import uuid as _uuid
from datetime import datetime, timezone
from decimal import Decimal

from . import ubl, signing, csr
from .client import FatooraClient
from .constants import INITIAL_PIH, SANDBOX_OTP

TEST_SELLER = ubl.Seller(
    name="Sahl POS Sandbox Test", vat_number="399999999900003", crn="1010010000",
    street="King Abdulaziz Road", building="1234", additional_number="5678",
    district="Al Olaya", city="Riyadh", postal_code="12345")


def _docs(prev_hash: str, start_icv: int):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    lines = [
        ubl.Line("سبحة تراب المدينة", Decimal("2"), Decimal("250.00")),
        ubl.Line("عطر نوماد 60 مل", Decimal("1"), Decimal("126.50")),
        ubl.Line("ماء 330 مل", Decimal("3"), Decimal("3.33")),     # forces a halala rounding
    ]
    inv_no = f"TST-INV-{start_icv:06d}"
    yield "invoice", ubl.Document("invoice", inv_no, str(_uuid.uuid4()), now, start_icv, prev_hash,
                                  TEST_SELLER, lines, payments=["cash", "card"], buyer_name="أبو غازي")
    yield "credit", ubl.Document("credit", f"TST-CN-{start_icv:06d}", str(_uuid.uuid4()), now,
                                 start_icv + 1, None, TEST_SELLER,
                                 [ubl.Line("سبحة تراب المدينة", Decimal("1"), Decimal("250.00"))],
                                 payments=["cash"], billing_reference=inv_no, reason="منتج تالف")
    yield "debit", ubl.Document("debit", f"TST-DN-{start_icv:06d}", str(_uuid.uuid4()), now,
                                start_icv + 2, None, TEST_SELLER,
                                [ubl.Line("فرق سعر", Decimal("1"), Decimal("10.00"))],   # net 8.70 + VAT 1.31 -> rounding -0.01
                                payments=["cash"], billing_reference=inv_no, reason="تصحيح سعر")


def _print_response(label: str, r):
    m = r.messages()
    status = (r.data.get("validationResults") or {}).get("status") or r.data.get("reportingStatus") or ""
    print(f"  {label}: HTTP {r.status} {status}")
    for k in ("errorMessages", "warningMessages"):
        for msg in m[k]:
            print(f"      {'ERROR' if k == 'errorMessages' else 'WARN '} {msg}")
    if not r.data and r.text:
        print("      body:", r.text[:400])


def run(environment: str = "sandbox", modes=("hex", "raw"), verbose: bool = False) -> int:
    client = FatooraClient(environment)
    print(f"ZATCA self-test against {environment} ({client.base})")

    # 1. key + CSR + compliance CSID
    key = csr.new_private_key()
    info = csr.CsrInfo(common_name="SAHL-TEST-R1", serial_number="1-Sahl|2-POS|3-TEST0001",
                       vat_number=TEST_SELLER.vat_number, org_name=TEST_SELLER.name,
                       org_unit="Sandbox Branch", location="Riyadh", industry="Retail")
    csr_b64 = csr.build_csr(key, info, environment)
    r = client.compliance_csid(csr_b64, SANDBOX_OTP)
    _print_response("compliance CSID", r)
    if not r.ok or "binarySecurityToken" not in r.data:
        print("  -> cannot continue without a compliance CSID")
        if verbose:
            print(r.text)
        return 1
    ccsid = r.data
    creds = signing.Credentials.from_csid(key, ccsid["binarySecurityToken"])
    print(f"  certificate issuer: {signing.issuer_name(creds.certificate())}")

    failures = 0
    best_mode = None
    for mode in modes:
        print(f"\n[signing mode: {mode}]")
        pih, icv, mode_ok = INITIAL_PIH, 1, True
        for kind, doc in _docs(INITIAL_PIH, 1):
            doc.icv, doc.pih = icv, pih
            xml, totals = ubl.build(doc)
            signed = signing.sign(xml, creds, mode=mode)
            r = client.compliance_check(signed.xml, signed.invoice_hash, doc.uuid, ccsid)
            _print_response(f"{kind:7s} (ICV {icv}, rounding {totals['rounding']})", r)
            st = (r.data.get("validationResults") or {}).get("status")
            if st not in ("PASS", "WARNING"):
                mode_ok = False
            if verbose:
                print(signed.xml.decode()[:3000])
            pih, icv = signed.invoice_hash, icv + 1
        if mode_ok and best_mode is None:
            best_mode = mode
        failures += 0 if mode_ok else 1

    if best_mode is None:
        print("\nRESULT: compliance checks failed in every signing mode — send this output.")
        return 2

    # 3. production CSID + one reported invoice (sandbox)
    print(f"\n[production CSID + reporting, mode {best_mode}]")
    r = client.production_csid(ccsid.get("requestID"), ccsid)
    _print_response("production CSID", r)
    if r.ok and "binarySecurityToken" in r.data:
        pcsid = r.data
        pcreds = signing.Credentials.from_csid(key, pcsid["binarySecurityToken"])
        doc = next(_docs(INITIAL_PIH, 1))[1]
        xml, _ = ubl.build(doc)
        signed = signing.sign(xml, pcreds, mode=best_mode)
        r = client.report(signed.xml, signed.invoice_hash, doc.uuid, pcsid)
        _print_response("reporting", r)

    print(f"\nRESULT: compliance checks passed with signing mode '{best_mode}'"
          + ("" if failures == 0 else f" ({failures} mode(s) failed — see above)"))
    return 0


if __name__ == "__main__":
    sys.exit(run(*(sys.argv[1:2] or ["sandbox"])))
