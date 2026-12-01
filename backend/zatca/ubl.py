"""UBL 2.1 XML for ZATCA simplified documents (invoice 388, credit note 381, debit note 383).

Amounts follow ZATCA's validation rules, computed from VAT-inclusive POS prices:

* line net      = round(line gross / (1 + rate), 2)
* line VAT      = round(line net x rate, 2)                     (BR-KSA-50)
* line w/ VAT   = line net + line VAT                           (BR-KSA-51)
* unit price    = net unit price, enough decimals that
                  round(price x qty, 2) == line net
* document VAT  = round(sum of line nets per rate x rate, 2)   (BR-S-09)
* payable       = what the customer actually paid (sum of gross lines); any
                  halala difference to (net + VAT) goes to PayableRoundingAmount.

The XML is built with lxml (never string templates) so every value is escaped,
then indented with 4 spaces — the layout the signing step expects.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from lxml import etree

from .constants import NS, TYPE_CODES, SIMPLIFIED_FLAGS, PAYMENT_MEANS

RIYADH = ZoneInfo("Asia/Riyadh")
_C2 = Decimal("0.01")


def d(x) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x if x is not None else 0))


def q2(x) -> Decimal:
    return d(x).quantize(_C2, rounding=ROUND_HALF_UP)


def money(x) -> str:
    return f"{q2(x):.2f}"


# ---------------------------------------------------------------- amounts

@dataclass
class Line:
    name: str
    quantity: Decimal
    unit_price: Decimal                 # VAT-inclusive, per unit (as sold at the POS)
    vat_rate: Decimal = Decimal("15")   # percent
    category: str | None = None         # S, Z, E, O — default S when rate > 0
    exemption_code: str | None = None   # VATEX-SA-xx for Z / E / O
    exemption_reason: str | None = None
    unit_code: str = "PCE"
    # computed
    gross: Decimal = field(default=Decimal(0))
    net: Decimal = field(default=Decimal(0))
    vat: Decimal = field(default=Decimal(0))
    net_unit_price: Decimal = field(default=Decimal(0))


def _net_unit_price(net: Decimal, qty: Decimal) -> Decimal:
    for places in range(2, 9):
        p = (net / qty).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        if q2(p * qty) == net:
            return p
    return (net / qty).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


def compute(lines: list[Line]) -> dict:
    """Fill each line's ZATCA amounts and return the document totals."""
    if not lines:
        raise ValueError("document has no lines")
    groups: dict[tuple, dict] = {}
    for ln in lines:
        ln.quantity = d(ln.quantity)
        ln.unit_price = d(ln.unit_price)
        ln.vat_rate = d(ln.vat_rate)
        if ln.quantity <= 0:
            raise ValueError(f"quantity must be positive: {ln.name}")
        if ln.category is None:
            ln.category = "S" if ln.vat_rate > 0 else None
        if ln.category is None:
            raise ValueError(f"a 0% line needs a tax category (Z/E/O) and exemption code: {ln.name}")
        if ln.category == "S" and ln.vat_rate <= 0:
            raise ValueError(f"standard-rated line with 0% rate: {ln.name}")
        if ln.category in ("Z", "E", "O") and (ln.vat_rate != 0 or not ln.exemption_code):
            raise ValueError(f"category {ln.category} needs rate 0 and an exemption code: {ln.name}")
        r = ln.vat_rate / 100
        ln.gross = q2(ln.unit_price * ln.quantity)
        ln.net = q2(ln.gross / (1 + r)) if r else ln.gross
        ln.vat = q2(ln.net * r)
        ln.net_unit_price = _net_unit_price(ln.net, ln.quantity)
        key = (ln.category, ln.vat_rate, ln.exemption_code, ln.exemption_reason)
        g = groups.setdefault(key, {"taxable": Decimal(0)})
        g["taxable"] += ln.net
    subtotals = []
    for (cat, rate, code, reason), g in groups.items():
        subtotals.append({"category": cat, "rate": rate, "exemption_code": code,
                          "exemption_reason": reason, "taxable": q2(g["taxable"]),
                          "tax": q2(g["taxable"] * rate / 100)})
    line_ext = q2(sum(ln.net for ln in lines))
    tax_total = q2(sum(s["tax"] for s in subtotals))
    tax_inclusive = line_ext + tax_total
    payable = q2(sum(ln.gross for ln in lines))
    return {"line_extension": line_ext, "tax_exclusive": line_ext, "tax_total": tax_total,
            "tax_inclusive": tax_inclusive, "payable": payable,
            "rounding": payable - tax_inclusive, "subtotals": subtotals}


# ---------------------------------------------------------------- document

@dataclass
class Seller:
    name: str                     # legal name as on the VAT certificate
    vat_number: str               # 15 digits, starts and ends with 3
    crn: str                      # commercial registration / unified number (schemeID CRN)
    street: str
    building: str                 # 4 digits
    district: str
    city: str
    postal_code: str              # 5 digits
    additional_number: str | None = None   # PlotIdentification
    crn_scheme: str = "CRN"


@dataclass
class Document:
    doc_type: str                 # invoice | credit | debit
    number: str                   # B01-INV-000001
    uuid: str
    issued_at: datetime           # aware (UTC) — rendered in Riyadh time
    icv: int                      # invoice counter value of this EGS unit
    pih: str                      # hash of the previous document of this EGS unit
    seller: Seller
    lines: list[Line]
    payments: list[str] = field(default_factory=lambda: ["cash"])   # methods used
    buyer_name: str | None = None
    billing_reference: str | None = None   # original invoice number (credit / debit)
    reason: str | None = None              # credit / debit note reason (BR-KSA-17)


def _local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(RIYADH)


def _q(prefix: str, tag: str) -> str:
    return "{%s}%s" % (NS[prefix], tag)


def _el(parent, qname: str, text=None, **attrib):
    prefix, tag = qname.split(":")
    e = etree.SubElement(parent, _q(prefix, tag), {k.replace("_", ""): v for k, v in attrib.items()})
    if text is not None:
        e.text = str(text)
    return e


def _sar(parent, qname, amount):
    return _el(parent, qname, money(amount), currencyID="SAR")


def _signature_extension(root):
    """The UBLExtensions skeleton (filled by signing.sign) — same structure as ZATCA's sample."""
    exts = etree.SubElement(root, _q("ext", "UBLExtensions"))
    ext = _el(exts, "ext:UBLExtension")
    _el(ext, "ext:ExtensionURI", "urn:oasis:names:specification:ubl:dsig:enveloped:xades")
    content = _el(ext, "ext:ExtensionContent")
    sigs = etree.SubElement(content, _q("sig", "UBLDocumentSignatures"),
                            nsmap={"sig": NS["sig"], "sac": NS["sac"], "sbc": NS["sbc"]})
    info = _el(sigs, "sac:SignatureInformation")
    _el(info, "cbc:ID", "urn:oasis:names:specification:ubl:signature:1")
    _el(info, "sbc:ReferencedSignatureID", "urn:oasis:names:specification:ubl:signature:Invoice")
    sig = etree.SubElement(info, _q("ds", "Signature"), {"Id": "signature"}, nsmap={"ds": NS["ds"]})
    si = _el(sig, "ds:SignedInfo")
    _el(si, "ds:CanonicalizationMethod", Algorithm="http://www.w3.org/2006/12/xml-c14n11")
    _el(si, "ds:SignatureMethod", Algorithm="http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256")
    ref = _el(si, "ds:Reference", Id="invoiceSignedData", URI="")
    tr = _el(ref, "ds:Transforms")
    for xp in ("not(//ancestor-or-self::ext:UBLExtensions)",
               "not(//ancestor-or-self::cac:Signature)",
               "not(//ancestor-or-self::cac:AdditionalDocumentReference[cbc:ID='QR'])"):
        t = _el(tr, "ds:Transform", Algorithm="http://www.w3.org/TR/1999/REC-xpath-19991116")
        _el(t, "ds:XPath", xp)
    _el(tr, "ds:Transform", Algorithm="http://www.w3.org/2006/12/xml-c14n11")
    _el(ref, "ds:DigestMethod", Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    _el(ref, "ds:DigestValue", "")
    ref2 = _el(si, "ds:Reference", Type="http://www.w3.org/2000/09/xmldsig#SignatureProperties",
               URI="#xadesSignedProperties")
    _el(ref2, "ds:DigestMethod", Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    _el(ref2, "ds:DigestValue", "")
    _el(sig, "ds:SignatureValue", "")
    x509 = _el(_el(sig, "ds:KeyInfo"), "ds:X509Data")
    _el(x509, "ds:X509Certificate", "")
    obj = _el(sig, "ds:Object")
    qp = etree.SubElement(obj, _q("xades", "QualifyingProperties"), {"Target": "signature"},
                          nsmap={"xades": NS["xades"]})
    sp = _el(qp, "xades:SignedProperties", Id="xadesSignedProperties")
    ssp = _el(sp, "xades:SignedSignatureProperties")
    _el(ssp, "xades:SigningTime", "")
    cert = _el(_el(ssp, "xades:SigningCertificate"), "xades:Cert")
    cd = _el(cert, "xades:CertDigest")
    _el(cd, "ds:DigestMethod", Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    _el(cd, "ds:DigestValue", "")
    iss = _el(cert, "xades:IssuerSerial")
    _el(iss, "ds:X509IssuerName", "")
    _el(iss, "ds:X509SerialNumber", "")


def _address(parent, s: Seller):
    a = _el(parent, "cac:PostalAddress")
    _el(a, "cbc:StreetName", s.street)
    _el(a, "cbc:BuildingNumber", s.building)
    if s.additional_number:
        _el(a, "cbc:PlotIdentification", s.additional_number)
    _el(a, "cbc:CitySubdivisionName", s.district)
    _el(a, "cbc:CityName", s.city)
    _el(a, "cbc:PostalZone", s.postal_code)
    _el(_el(a, "cac:Country"), "cbc:IdentificationCode", "SA")


def _tax_category(parent, qname, cat, rate, code=None, reason=None):
    tc = _el(parent, qname)
    _el(tc, "cbc:ID", cat, schemeID="UN/ECE 5305", schemeAgencyID="6")
    _el(tc, "cbc:Percent", f"{d(rate):.2f}")
    if code:
        _el(tc, "cbc:TaxExemptionReasonCode", code)
        _el(tc, "cbc:TaxExemptionReason", reason or code)
    _el(_el(tc, "cac:TaxScheme"), "cbc:ID", "VAT", schemeID="UN/ECE 5153", schemeAgencyID="6")


def validate(doc: Document) -> list[str]:
    """Data checks ZATCA would otherwise reject (seller identity and address)."""
    s, errs = doc.seller, []
    v = (s.vat_number or "").strip()
    if not (len(v) == 15 and v.isdigit() and v[0] == "3" and v[-1] == "3"):
        errs.append("الرقم الضريبي يجب أن يكون 15 رقماً يبدأ وينتهي بالرقم 3")
    if not (s.building or "").isdigit() or len(s.building) != 4:
        errs.append("رقم المبنى في العنوان الوطني يجب أن يكون 4 أرقام")
    if not (s.postal_code or "").isdigit() or len(s.postal_code) != 5:
        errs.append("الرمز البريدي يجب أن يكون 5 أرقام")
    for label, val in (("اسم الشارع", s.street), ("الحي", s.district), ("المدينة", s.city),
                       ("الاسم النظامي", s.name), ("رقم السجل", s.crn)):
        if not (val or "").strip():
            errs.append(f"{label} مطلوب")
    if doc.doc_type in ("credit", "debit"):
        if not doc.billing_reference:
            errs.append("الإشعار يجب أن يشير إلى الفاتورة الأصلية")
        if not (doc.reason or "").strip():
            errs.append("سبب إصدار الإشعار مطلوب")
    if doc.doc_type not in TYPE_CODES:
        errs.append(f"نوع مستند غير معروف: {doc.doc_type}")
    return errs


def build(doc: Document) -> tuple[bytes, dict]:
    """Return (unsigned XML bytes, totals). The QR and signature fields are left empty."""
    errs = validate(doc)
    if errs:
        raise ValueError("; ".join(errs))
    totals = compute(doc.lines)
    local = _local(doc.issued_at)

    root = etree.Element(_q("inv", "Invoice"),
                         nsmap={None: NS["inv"], "cac": NS["cac"], "cbc": NS["cbc"], "ext": NS["ext"]})
    _signature_extension(root)
    _el(root, "cbc:ProfileID", "reporting:1.0")
    _el(root, "cbc:ID", doc.number)
    _el(root, "cbc:UUID", doc.uuid)
    _el(root, "cbc:IssueDate", local.strftime("%Y-%m-%d"))
    _el(root, "cbc:IssueTime", local.strftime("%H:%M:%S"))
    _el(root, "cbc:InvoiceTypeCode", TYPE_CODES[doc.doc_type], name=SIMPLIFIED_FLAGS)
    _el(root, "cbc:DocumentCurrencyCode", "SAR")
    _el(root, "cbc:TaxCurrencyCode", "SAR")
    if doc.doc_type in ("credit", "debit"):
        br = _el(_el(root, "cac:BillingReference"), "cac:InvoiceDocumentReference")
        _el(br, "cbc:ID", doc.billing_reference)
    adr = _el(root, "cac:AdditionalDocumentReference")
    _el(adr, "cbc:ID", "ICV")
    _el(adr, "cbc:UUID", str(int(doc.icv)))
    adr = _el(root, "cac:AdditionalDocumentReference")
    _el(adr, "cbc:ID", "PIH")
    _el(_el(adr, "cac:Attachment"), "cbc:EmbeddedDocumentBinaryObject", doc.pih, mimeCode="text/plain")
    adr = _el(root, "cac:AdditionalDocumentReference")
    _el(adr, "cbc:ID", "QR")
    _el(_el(adr, "cac:Attachment"), "cbc:EmbeddedDocumentBinaryObject", "", mimeCode="text/plain")
    sg = _el(root, "cac:Signature")
    _el(sg, "cbc:ID", "urn:oasis:names:specification:ubl:signature:Invoice")
    _el(sg, "cbc:SignatureMethod", "urn:oasis:names:specification:ubl:dsig:enveloped:xades")

    s = doc.seller
    party = _el(_el(root, "cac:AccountingSupplierParty"), "cac:Party")
    _el(_el(party, "cac:PartyIdentification"), "cbc:ID", s.crn, schemeID=s.crn_scheme)
    _address(party, s)
    pts = _el(party, "cac:PartyTaxScheme")
    _el(pts, "cbc:CompanyID", s.vat_number)
    _el(_el(pts, "cac:TaxScheme"), "cbc:ID", "VAT")
    _el(_el(party, "cac:PartyLegalEntity"), "cbc:RegistrationName", s.name)

    cust = _el(root, "cac:AccountingCustomerParty")
    if doc.buyer_name:
        cp = _el(cust, "cac:Party")
        _el(_el(cp, "cac:PartyLegalEntity"), "cbc:RegistrationName", doc.buyer_name)

    _el(_el(root, "cac:Delivery"), "cbc:ActualDeliveryDate", local.strftime("%Y-%m-%d"))
    methods = list(dict.fromkeys(doc.payments or ["cash"]))
    for i, m in enumerate(methods):
        pm = _el(root, "cac:PaymentMeans")
        _el(pm, "cbc:PaymentMeansCode", PAYMENT_MEANS.get(m, "10"))
        if i == 0 and doc.doc_type in ("credit", "debit"):
            _el(pm, "cbc:InstructionNote", doc.reason)

    tt = _el(root, "cac:TaxTotal")
    _sar(tt, "cbc:TaxAmount", totals["tax_total"])
    for st in totals["subtotals"]:
        sub = _el(tt, "cac:TaxSubtotal")
        _sar(sub, "cbc:TaxableAmount", st["taxable"])
        _sar(sub, "cbc:TaxAmount", st["tax"])
        _tax_category(sub, "cac:TaxCategory", st["category"], st["rate"],
                      st["exemption_code"], st["exemption_reason"])
    _sar(_el(root, "cac:TaxTotal"), "cbc:TaxAmount", totals["tax_total"])

    lmt = _el(root, "cac:LegalMonetaryTotal")
    _sar(lmt, "cbc:LineExtensionAmount", totals["line_extension"])
    _sar(lmt, "cbc:TaxExclusiveAmount", totals["tax_exclusive"])
    _sar(lmt, "cbc:TaxInclusiveAmount", totals["tax_inclusive"])
    _sar(lmt, "cbc:AllowanceTotalAmount", 0)
    _sar(lmt, "cbc:PrepaidAmount", 0)
    if totals["rounding"]:
        _sar(lmt, "cbc:PayableRoundingAmount", totals["rounding"])
    _sar(lmt, "cbc:PayableAmount", totals["payable"])

    for i, ln in enumerate(doc.lines, start=1):
        il = _el(root, "cac:InvoiceLine")
        _el(il, "cbc:ID", i)
        _el(il, "cbc:InvoicedQuantity", f"{ln.quantity:.6f}", unitCode=ln.unit_code)
        _sar(il, "cbc:LineExtensionAmount", ln.net)
        ltt = _el(il, "cac:TaxTotal")
        _sar(ltt, "cbc:TaxAmount", ln.vat)
        _sar(ltt, "cbc:RoundingAmount", ln.net + ln.vat)
        item = _el(il, "cac:Item")
        _el(item, "cbc:Name", ln.name)
        ctc = _el(item, "cac:ClassifiedTaxCategory")
        _el(ctc, "cbc:ID", ln.category)
        _el(ctc, "cbc:Percent", f"{ln.vat_rate:.2f}")
        _el(_el(ctc, "cac:TaxScheme"), "cbc:ID", "VAT")
        _el(_el(il, "cac:Price"), "cbc:PriceAmount", f"{ln.net_unit_price}", currencyID="SAR")

    etree.indent(root, space="    ")
    xml = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
    return xml, totals
