"""Constants shared by the ZATCA engine."""
import base64
import hashlib

NS = {
    "inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "ext": "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2",
    "sig": "urn:oasis:names:specification:ubl:schema:xsd:CommonSignatureComponents-2",
    "sac": "urn:oasis:names:specification:ubl:schema:xsd:SignatureAggregateComponents-2",
    "sbc": "urn:oasis:names:specification:ubl:schema:xsd:SignatureBasicComponents-2",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
    "xades": "http://uri.etsi.org/01903/v1.3.2#",
}

# PIH of the first document of a chain: base64 of the hex SHA-256 of "0".
# (invoicing.INITIAL_PIH carried a corrupted tail; Phase 2 must use this exact value.)
INITIAL_PIH = base64.b64encode(hashlib.sha256(b"0").hexdigest().encode()).decode()
assert INITIAL_PIH == "NWZlY2ViNjZmZmM4NmYzOGQ5NTI3ODZjNmQ2OTZjNzljMmRiYzIzOWRkNGU5MWI0NjcyOWQ3M2EyN2ZiNTdlOQ=="

# InvoiceTypeCode (UNTDID 1001) and the KSA transaction-type flags (name attribute).
TYPE_CODES = {"invoice": "388", "credit": "381", "debit": "383"}
SIMPLIFIED_FLAGS = "0200000"   # 02 = simplified; third-party/nominal/export/summary/self-billed = 0

# Payment means (UNTDID 4461)
PAYMENT_MEANS = {"cash": "10", "card": "48", "transfer": "42", "credit": "30"}

# Fatoora gateway
API_URLS = {
    "sandbox": "https://gw-fatoora.zatca.gov.sa/e-invoicing/developer-portal/",
    "simulation": "https://gw-fatoora.zatca.gov.sa/e-invoicing/simulation/",
    "production": "https://gw-fatoora.zatca.gov.sa/e-invoicing/core/",
}
# Certificate template name extension (1.3.6.1.4.1.311.20.2), DER-encoded string.
CERT_TEMPLATE = {
    "production": b"\x0c\x12ZATCA-Code-Signing",
    "simulation": b"\x13\x15PREZATCA-Code-Signing",
    "sandbox": b"\x13\x15PREZATCA-Code-Signing",
}
SANDBOX_OTP = "123345"           # developer-portal accepts this fixed OTP
CSR_INVOICE_TYPE = "0100"        # TSCZ: simplified invoices only (POS is B2C)
