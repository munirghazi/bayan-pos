"""ZATCA Phase 2 engine: UBL amounts, hash, signature, signed properties, QR, CSR.

Runs offline with a self-signed secp256k1 certificate; the end-to-end check
against ZATCA's sandbox is `manage.py zatca-selftest` (needs internet)."""
import base64
import datetime as dt
import hashlib
import re
from decimal import Decimal

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import NameOID
from lxml import etree

from zatca import ubl, signing, csr
from zatca.constants import INITIAL_PIH, NS

SELLER = ubl.Seller(name="شركة رؤية الدولية", vat_number="300000000000003", crn="7028158579",
                    street="معاذ التميمي", building="6522", additional_number="4816",
                    district="حي الرويس", city="جدة", postal_code="23214")


@pytest.fixture(scope="module")
def creds():
    key_pem = csr.new_private_key()
    key = serialization.load_pem_private_key(key_pem, None)
    issuer = x509.Name([x509.NameAttribute(NameOID.DOMAIN_COMPONENT, "local"),
                        x509.NameAttribute(NameOID.COMMON_NAME, "TEST-SubCA-1")])
    cert = (x509.CertificateBuilder().subject_name(issuer).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(987654321)
            .not_valid_before(dt.datetime(2026, 1, 1)).not_valid_after(dt.datetime(2031, 1, 1))
            .sign(key, hashes.SHA256()))
    return signing.Credentials(key_pem, base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode())


def _doc(kind="invoice", lines=None, icv=1, pih=INITIAL_PIH, **kw):
    return ubl.Document(kind, f"B01-{'INV' if kind == 'invoice' else 'CN'}-{icv:06d}",
                        "3cf5ee18-ee25-44ea-a444-2c37ba7f28be",
                        dt.datetime(2026, 12, 1, 9, 30, 0, tzinfo=dt.timezone.utc), icv, pih, SELLER,
                        lines or [ubl.Line("سبحة", Decimal("2"), Decimal("250.00"))], **kw)


def test_amounts_follow_zatca_rules():
    lines = [ubl.Line("A", Decimal("3"), Decimal("5.00")), ubl.Line("B", Decimal("1"), Decimal("10.00"))]
    t = ubl.compute(lines)
    a, b = lines
    assert (a.gross, a.net, a.vat) == (Decimal("15.00"), Decimal("13.04"), Decimal("1.96"))
    assert (b.gross, b.net, b.vat) == (Decimal("10.00"), Decimal("8.70"), Decimal("1.31"))
    for ln in lines:                                   # BR-KSA-50 and price x qty = line net
        assert ln.vat == ubl.q2(ln.net * ln.vat_rate / 100)
        assert ubl.q2(ln.net_unit_price * ln.quantity) == ln.net
    assert t["tax_total"] == ubl.q2(t["line_extension"] * Decimal("0.15"))
    assert t["payable"] == Decimal("25.00")            # what the customer paid
    assert t["tax_inclusive"] + t["rounding"] == t["payable"]


def test_zero_rated_line_needs_category_and_reason():
    with pytest.raises(ValueError):
        ubl.compute([ubl.Line("X", Decimal("1"), Decimal("5"), vat_rate=Decimal("0"))])
    t = ubl.compute([ubl.Line("X", Decimal("1"), Decimal("5"), vat_rate=Decimal("0"), category="Z",
                              exemption_code="VATEX-SA-35", exemption_reason="Medicines")])
    assert t["tax_total"] == 0 and t["subtotals"][0]["exemption_code"] == "VATEX-SA-35"


def test_seller_validation_messages():
    bad = ubl.Seller(name="x", vat_number="12345", crn="1", street="s", building="12",
                     district="d", city="c", postal_code="999")
    errs = ubl.validate(_doc(lines=None).__class__("invoice", "N", "u", dt.datetime.now(dt.timezone.utc),
                                                     1, INITIAL_PIH, bad, [ubl.Line("A", 1, 1)]))
    assert len(errs) == 3
    with pytest.raises(ValueError):
        ubl.build(_doc("credit"))                     # credit note without reference / reason


def test_invoice_xml_structure():
    xml, totals = ubl.build(_doc(payments=["cash", "card"], buyer_name="أبو غازي"))
    root = etree.fromstring(xml)
    g = lambda p: root.xpath(p, namespaces=NS)
    assert g("/inv:Invoice/cbc:InvoiceTypeCode")[0].get("name") == "0200000"
    assert g("/inv:Invoice/cbc:IssueTime")[0].text == "12:30:00"          # Riyadh time
    assert g("//cac:AdditionalDocumentReference[cbc:ID='ICV']/cbc:UUID")[0].text == "1"
    assert g("//cac:AdditionalDocumentReference[cbc:ID='PIH']//cbc:EmbeddedDocumentBinaryObject")[0].text == INITIAL_PIH
    assert [e.text for e in g("//cac:PaymentMeans/cbc:PaymentMeansCode")] == ["10", "48"]
    assert g("//cac:AccountingCustomerParty//cbc:RegistrationName")[0].text == "أبو غازي"
    assert g("//cac:LegalMonetaryTotal/cbc:PayableAmount")[0].text == "500.00"
    assert len(g("/inv:Invoice/cac:TaxTotal")) == 2


def test_credit_note_has_reference_and_reason():
    xml, _ = ubl.build(_doc("credit", billing_reference="B01-INV-000001", reason="منتج تالف"))
    root = etree.fromstring(xml)
    assert root.xpath("//cbc:InvoiceTypeCode", namespaces=NS)[0].text == "381"
    assert root.xpath("//cac:BillingReference//cbc:ID", namespaces=NS)[0].text == "B01-INV-000001"
    assert root.xpath("//cac:PaymentMeans/cbc:InstructionNote", namespaces=NS)[0].text == "منتج تالف"


def test_hash_ignores_signature_and_qr_but_not_content(creds):
    xml, _ = ubl.build(_doc())
    signed = signing.sign(xml, creds)
    assert signing.invoice_hash(signed.xml) == signing.invoice_hash(xml) == signed.invoice_hash
    tampered = signed.xml.replace(b"500.00", b"400.00")
    assert signing.invoice_hash(tampered) != signed.invoice_hash


@pytest.mark.parametrize("mode", ["hex", "raw"])
def test_signature_verifies(creds, mode):
    xml, _ = ubl.build(_doc())
    s = signing.sign(xml, creds, mode=mode)
    assert signing.verify_signature(creds.certificate(), signing.invoice_digest(s.xml), s.signature, mode)


def test_signed_properties_digest_matches_document_text(creds):
    s = signing.sign(ubl.build(_doc())[0], creds).xml.decode()
    seg = s[s.index("<xades:SignedProperties"):s.index("</xades:SignedProperties>") + 25]
    seg = seg.replace("<xades:SignedProperties Id=",
                      '<xades:SignedProperties xmlns:xades="http://uri.etsi.org/01903/v1.3.2#" Id=')
    for t in ("DigestMethod", "DigestValue", "X509IssuerName", "X509SerialNumber"):
        seg = seg.replace(f"<ds:{t}", f'<ds:{t} xmlns:ds="http://www.w3.org/2000/09/xmldsig#"')
    expected = base64.b64encode(hashlib.sha256(seg.encode()).hexdigest().encode()).decode()
    got = re.search(r'URI="#xadesSignedProperties">\s*<ds:DigestMethod[^>]*/>\s*<ds:DigestValue>([^<]+)<', s).group(1)
    assert got == expected


def test_qr_has_nine_tags(creds):
    s = signing.sign(ubl.build(_doc())[0], creds)
    q = signing.parse_qr(s.qr)
    cert = creds.certificate()
    assert sorted(q) == list(range(1, 10))
    assert q[1].decode() == SELLER.name and q[2].decode() == SELLER.vat_number
    assert q[3].decode() == "2026-12-01T12:30:00"
    assert (q[4].decode(), q[5].decode()) == ("500.00", "65.22")
    assert q[6].decode() == s.invoice_hash and q[7].decode() == s.signature
    assert q[8] == cert.public_key().public_bytes(serialization.Encoding.DER,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo)
    assert q[9] == cert.signature


def test_qr_total_is_amount_due_when_rounded(creds):
    # 10.00 incl. VAT -> net 8.70 + VAT 1.31 = 10.01; customer pays 10.00 (rounding -0.01).
    s = signing.sign(ubl.build(_doc(lines=[ubl.Line("X", Decimal("1"), Decimal("10.00"))]))[0], creds)
    root = etree.fromstring(s.xml)
    assert root.xpath("//cac:LegalMonetaryTotal/cbc:PayableRoundingAmount", namespaces=NS)[0].text == "-0.01"
    assert signing.parse_qr(s.qr)[4].decode() == "10.00"          # BT-115, not 10.01


def test_chain_links_documents(creds):
    first = signing.sign(ubl.build(_doc(icv=1))[0], creds)
    second_xml, _ = ubl.build(_doc(icv=2, pih=first.invoice_hash))
    root = etree.fromstring(second_xml)
    pih = root.xpath("//cac:AdditionalDocumentReference[cbc:ID='PIH']//cbc:EmbeddedDocumentBinaryObject",
                     namespaces=NS)[0].text
    assert pih == first.invoice_hash


def test_initial_pih_constant():
    assert INITIAL_PIH == base64.b64encode(hashlib.sha256(b"0").hexdigest().encode()).decode()


def test_csr_contains_zatca_fields():
    key = csr.new_private_key()
    info = csr.CsrInfo(common_name="SAHL-B01-R1", serial_number="1-Sahl|2-POS|3-R1",
                       vat_number="300000000000003", org_name="Ruya International",
                       org_unit="Bayinat", location="Jeddah", industry="Retail")
    pem = base64.b64decode(csr.build_csr(key, info, "simulation"))
    req = x509.load_pem_x509_csr(pem)
    assert req.is_signature_valid
    san = req.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    attrs = {a.oid.dotted_string: a.value for a in san.get_values_for_type(x509.DirectoryName)[0]}
    assert attrs["2.5.4.12"] == "0100" and attrs["0.9.2342.19200300.100.1.1"] == "300000000000003"
    tmpl = req.extensions.get_extension_for_oid(x509.ObjectIdentifier("1.3.6.1.4.1.311.20.2")).value.value
    assert tmpl.endswith(b"PREZATCA-Code-Signing")
    with pytest.raises(ValueError):
        csr.build_csr(key, csr.CsrInfo(**{**info.__dict__, "vat_number": "123"}), "simulation")
