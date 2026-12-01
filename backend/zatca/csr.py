"""EGS private key and the Certificate Signing Request ZATCA expects.

One EGS (e-invoice generation solution) unit = one POS register. Each unit has
its own key, certificate (CSID), invoice counter (ICV) and hash chain (PIH).
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ObjectIdentifier

from .constants import CERT_TEMPLATE, CSR_INVOICE_TYPE

MAX_LEN = 64


def new_private_key() -> bytes:
    key = ec.generate_private_key(ec.SECP256K1())
    return key.private_bytes(serialization.Encoding.PEM,
                             serialization.PrivateFormat.TraditionalOpenSSL,
                             serialization.NoEncryption())


@dataclass
class CsrInfo:
    common_name: str          # unique EGS name, e.g. "SAHL-B01-R3"
    serial_number: str        # "1-<solution>|2-<version>|3-<unit serial>"
    vat_number: str           # organization identifier (15 digits)
    org_name: str             # legal name (O)
    org_unit: str             # branch name, or the first 10 digits of the VAT number (OU)
    location: str             # registered address of the unit (short)
    industry: str             # business category
    invoice_type: str = CSR_INVOICE_TYPE
    country: str = "SA"


def validate(info: CsrInfo) -> list[str]:
    errs = []
    for k, v in info.__dict__.items():
        if not (v or "").strip():
            errs.append(f"{k} is required")
        elif len(v) > MAX_LEN:
            errs.append(f"{k} is longer than {MAX_LEN} characters")
    v = info.vat_number
    if not (len(v) == 15 and v.isdigit() and v[0] == "3" and v[-1] == "3"):
        errs.append("vat_number must be 15 digits starting and ending with 3")
    if v[10:11] == "1" and info.org_unit != v[:10]:
        errs.append("for a VAT group (11th digit 1) the organization unit must be the 10-digit TIN")
    return errs


def build_csr(private_key_pem: bytes, info: CsrInfo, environment: str) -> str:
    """Return the CSR as ZATCA's API expects it: base64 of the PEM text."""
    errs = validate(info)
    if errs:
        raise ValueError("; ".join(errs))
    key = serialization.load_pem_private_key(private_key_pem, password=None)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, info.country),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, info.org_unit),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, info.org_name),
        x509.NameAttribute(NameOID.COMMON_NAME, info.common_name),
        x509.NameAttribute(ObjectIdentifier("2.5.4.97"), info.vat_number),
    ])
    san = x509.SubjectAlternativeName([x509.DirectoryName(x509.Name([
        x509.NameAttribute(ObjectIdentifier("2.5.4.4"), info.serial_number),     # SN
        x509.NameAttribute(NameOID.USER_ID, info.vat_number),                    # UID
        x509.NameAttribute(NameOID.TITLE, info.invoice_type),                    # invoice types TSCZ
        x509.NameAttribute(ObjectIdentifier("2.5.4.26"), info.location),         # registeredAddress
        x509.NameAttribute(ObjectIdentifier("2.5.4.15"), info.industry),         # businessCategory
    ]))])
    builder = (x509.CertificateSigningRequestBuilder()
               .subject_name(subject)
               .add_extension(x509.UnrecognizedExtension(ObjectIdentifier("1.3.6.1.4.1.311.20.2"),
                                                         CERT_TEMPLATE[environment]), critical=False)
               .add_extension(san, critical=False))
    csr = builder.sign(key, hashes.SHA256())
    return base64.b64encode(csr.public_bytes(serialization.Encoding.PEM)).decode()
