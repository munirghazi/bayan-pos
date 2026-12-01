"""ZATCA e-invoicing Phase 2 (Integration) engine for Sahl POS.

Pure library — no database, no web framework — so it can be unit-tested and
run from the command line on the server against ZATCA's sandbox:

* ``ubl``      builds the UBL 2.1 XML of a simplified invoice / credit / debit note
               and the ZATCA-consistent amounts (line net, line VAT, rounding);
* ``signing``  invoice hash, ECDSA signature, XAdES signed properties, Phase 2 QR;
* ``csr``      EC secp256k1 key + the certificate signing request ZATCA expects;
* ``client``   the Fatoora API (compliance CSID, compliance checks, production
               CSID, reporting / clearance);
* ``selftest`` an end-to-end run against the developer-portal sandbox.

Algorithms follow ZATCA's Security Features Implementation Standard and mirror
Odoo 17's ``l10n_sa_edi`` (which Ruya's Odoo already uses against Fatoora), so
both systems produce documents the same way.
"""
