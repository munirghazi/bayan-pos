"""Invoice hash, ECDSA signature, XAdES signed properties and Phase 2 QR.

Rules (ZATCA Security Features Implementation Standard; same as Odoo 17 l10n_sa_edi):

* Invoice hash   — remove ext:UBLExtensions, cac:Signature and the QR
                   AdditionalDocumentReference (XSL identity transform, so the
                   surrounding whitespace stays exactly as in the document),
                   canonicalize (C14N), SHA-256, base64 of the binary digest.
* Signature      — ECDSA (secp256k1, SHA-256) with the EGS private key.
                   ``mode='hex'`` signs the hex digest text (Odoo's way, the
                   default); ``mode='raw'`` signs the 32-byte digest (the ZATCA
                   SDK samples' way). The sandbox self-test reports both.
* Certificate digest — base64 of the hex SHA-256 of the certificate's base64 text.
* SignedProperties digest — base64 of the hex SHA-256 of the SignedProperties
                   element serialized with the indentation ZATCA's validator expects.
* QR (simplified) — TLV tags 1-9: seller, VAT no., timestamp, amount due (BT-115),
                   VAT, invoice hash, signature, public key, certificate signature.
"""
from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from lxml import etree

from .constants import NS

_PREHASH_XSL = etree.XSLT(etree.XML(b"""<?xml version="1.0" encoding="UTF-8"?>
<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
                xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
                version="1.0">
    <xsl:output omit-xml-declaration="yes" indent="no"/>
    <xsl:template match="node() | @*">
        <xsl:copy><xsl:apply-templates select="node() | @*"/></xsl:copy>
    </xsl:template>
    <xsl:template match="//*[local-name()='Invoice']//*[local-name()='UBLExtensions']"/>
    <xsl:template match="//*[local-name()='AdditionalDocumentReference'][cbc:ID[normalize-space(text()) = 'QR']]"/>
    <xsl:template match="//*[local-name()='Invoice']//*[local-name()='Signature']"/>
</xsl:stylesheet>"""))


# ---------------------------------------------------------------- hash

def canonical_prehash(xml: bytes) -> bytes:
    root = etree.fromstring(xml)
    return etree.tostring(_PREHASH_XSL(root), method="c14n", exclusive=False, with_comments=False)


def invoice_digest(xml: bytes) -> bytes:
    return hashlib.sha256(canonical_prehash(xml)).digest()


def invoice_hash(xml: bytes) -> str:
    """base64 of the SHA-256 digest — the value used for DigestValue, PIH and QR tag 6."""
    return base64.b64encode(invoice_digest(xml)).decode()


# ---------------------------------------------------------------- keys / certificate

@dataclass
class Credentials:
    private_key_pem: bytes
    certificate_b64: str        # base64 DER text, i.e. base64-decoded binarySecurityToken

    @classmethod
    def from_csid(cls, private_key_pem: bytes, binary_security_token: str) -> "Credentials":
        return cls(private_key_pem, base64.b64decode(binary_security_token).decode())

    def private_key(self):
        return serialization.load_pem_private_key(self.private_key_pem, password=None)

    def certificate(self) -> x509.Certificate:
        return x509.load_der_x509_certificate(base64.b64decode(self.certificate_b64))


def certificate_digest(certificate_b64: str) -> str:
    return base64.b64encode(hashlib.sha256(certificate_b64.encode()).hexdigest().encode()).decode()


def certificate_vat_number(cert: x509.Certificate) -> str | None:
    """The VAT number a CSID certificate is issued for (SAN dirName UID, then the subject's
    organizationIdentifier, then any 3…3 number in the subject). ZATCA refuses documents
    whose seller VAT differs from it (certificate-permissions)."""
    import re
    uid = x509.ObjectIdentifier("0.9.2342.19200300.100.1.1")
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        for name in san.get_values_for_type(x509.DirectoryName):
            for attr in name.get_attributes_for_oid(uid):
                if re.fullmatch(r"3\d{13}3", attr.value):
                    return attr.value
    except x509.ExtensionNotFound:
        pass
    for attr in cert.subject.get_attributes_for_oid(x509.ObjectIdentifier("2.5.4.97")):
        if re.fullmatch(r"3\d{13}3", attr.value):
            return attr.value
    m = re.search(r"3\d{13}3", cert.subject.rfc4514_string())
    return m.group(0) if m else None


def issuer_name(cert: x509.Certificate) -> str:
    return ", ".join(rdn.rfc4514_string() for rdn in cert.issuer.rdns[::-1])


def sign_digest(private_key, digest: bytes, mode: str = "hex") -> str:
    message = digest.hex().encode() if mode == "hex" else digest
    return base64.b64encode(private_key.sign(message, ec.ECDSA(hashes.SHA256()))).decode()


def verify_signature(cert: x509.Certificate, digest: bytes, signature_b64: str, mode: str = "hex") -> bool:
    message = digest.hex().encode() if mode == "hex" else digest
    try:
        cert.public_key().verify(base64.b64decode(signature_b64), message, ec.ECDSA(hashes.SHA256()))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- signed properties

def signed_properties_digest(signing_time: str, cert_digest: str, issuer: str, serial: str) -> str:
    """SHA-256 of SignedProperties laid out as ZATCA's validator reads it: children
    indented 4 spaces per level under a 36-space base (Odoo 17 l10n_sa_edi)."""
    X, DS = NS["xades"], NS["ds"]
    sp = etree.Element("{%s}SignedProperties" % X, {"Id": "xadesSignedProperties"}, nsmap={"xades": X})
    ssp = etree.SubElement(sp, "{%s}SignedSignatureProperties" % X)
    etree.SubElement(ssp, "{%s}SigningTime" % X).text = signing_time
    cert = etree.SubElement(etree.SubElement(ssp, "{%s}SigningCertificate" % X), "{%s}Cert" % X)
    cd = etree.SubElement(cert, "{%s}CertDigest" % X)
    etree.SubElement(cd, "{%s}DigestMethod" % DS, {"Algorithm": "http://www.w3.org/2001/04/xmlenc#sha256"},
                     nsmap={"ds": DS})
    etree.SubElement(cd, "{%s}DigestValue" % DS, nsmap={"ds": DS}).text = cert_digest
    iss = etree.SubElement(cert, "{%s}IssuerSerial" % X)
    etree.SubElement(iss, "{%s}X509IssuerName" % DS, nsmap={"ds": DS}).text = issuer
    etree.SubElement(iss, "{%s}X509SerialNumber" % DS, nsmap={"ds": DS}).text = serial
    etree.indent(sp, space="    ")
    lines = etree.tostring(sp).decode().split("\n")
    text = "\n".join([lines[0]] + [(" " * 36) + ln for ln in lines[1:]]) + "\n"
    final = etree.tostring(etree.fromstring(text))
    return base64.b64encode(hashlib.sha256(final).hexdigest().encode()).decode()


# ---------------------------------------------------------------- QR

def _tlv(tag: int, value: bytes) -> bytes:
    if len(value) > 255:
        value = value[:255]
    return bytes([tag, len(value)]) + value


def build_qr(xml_root, inv_hash: str, signature_b64: str, cert: x509.Certificate,
             simplified: bool = True) -> str:
    def val(xpath):
        return xml_root.xpath(xpath, namespaces=NS)[0].text.strip()
    seller = val("/inv:Invoice/cac:AccountingSupplierParty/cac:Party/cac:PartyLegalEntity/cbc:RegistrationName")
    vat_no = val("/inv:Invoice/cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID")
    stamp = f"{val('/inv:Invoice/cbc:IssueDate')}T{val('/inv:Invoice/cbc:IssueTime')}"
    total = val("/inv:Invoice/cac:LegalMonetaryTotal/cbc:PayableAmount")   # BT-115 (ZATCA sandbox rule)
    vat = val("/inv:Invoice/cac:TaxTotal/cbc:TaxAmount")
    pub = cert.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    out = (_tlv(1, seller.encode()) + _tlv(2, vat_no.encode()) + _tlv(3, stamp.encode()) +
           _tlv(4, total.encode()) + _tlv(5, vat.encode()) + _tlv(6, inv_hash.encode()) +
           _tlv(7, signature_b64.encode()) + _tlv(8, pub))
    if simplified:
        out += _tlv(9, cert.signature)
    return base64.b64encode(out).decode()


def parse_qr(qr_b64: str) -> dict[int, bytes]:
    raw, out, i = base64.b64decode(qr_b64), {}, 0
    while i < len(raw):
        tag, ln = raw[i], raw[i + 1]
        out[tag] = raw[i + 2:i + 2 + ln]
        i += 2 + ln
    return out


# ---------------------------------------------------------------- sign

@dataclass
class Signed:
    xml: bytes
    invoice_hash: str       # base64 digest — next document's PIH
    signature: str
    qr: str


def sign(unsigned_xml: bytes, creds: Credentials, mode: str = "hex",
         signing_time: datetime | None = None) -> Signed:
    root = etree.fromstring(unsigned_xml)
    digest = invoice_digest(unsigned_xml)
    inv_hash = base64.b64encode(digest).decode()
    cert = creds.certificate()
    signature = sign_digest(creds.private_key(), digest, mode)

    t = (signing_time or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cdig = certificate_digest(creds.certificate_b64)
    iss = issuer_name(cert)
    serial = str(cert.serial_number)
    spd = signed_properties_digest(t, cdig, iss, serial)

    def put(xpath, text):
        root.xpath(xpath, namespaces=NS)[0].text = text
    put("//ds:Reference[@Id='invoiceSignedData']/ds:DigestValue", inv_hash)
    put("//ds:Reference[@URI='#xadesSignedProperties']/ds:DigestValue", spd)
    put("//ds:SignatureValue", signature)
    put("//ds:X509Certificate", creds.certificate_b64)
    put("//xades:SigningTime", t)
    put("//xades:CertDigest/ds:DigestValue", cdig)
    put("//ds:X509IssuerName", iss)
    put("//ds:X509SerialNumber", serial)
    qr = build_qr(root, inv_hash, signature, cert, simplified=True)
    put("//cac:AdditionalDocumentReference[cbc:ID='QR']/cac:Attachment/cbc:EmbeddedDocumentBinaryObject", qr)

    xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
    # The fields filled above are all outside the hashed content.
    assert invoice_digest(xml) == digest, "filling the signature changed the invoice hash"
    return Signed(xml, inv_hash, signature, qr)
