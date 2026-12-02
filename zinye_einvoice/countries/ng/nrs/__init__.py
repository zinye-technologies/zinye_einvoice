"""Nigeria Revenue Service (NRS) e-invoicing, shared by every Nigerian provider.

Nigeria clears B2B and B2G invoices centrally on the NRS Merchant Buyer
Solution (MBS): an invoice has no fiscal validity until MBS has validated and
signed it. Taxpayers reach MBS directly (own API keys) or through an
accredited System Integrator / Access Point Provider. Either way the
document is the same NRS JSON (UBL 2.1 data model), so everything that is
about the document lives here, once:

    codes.py    NRS code lists and API paths (the constants to re-check
                against the NRS API docs before go-live)
    irn.py      the Invoice Reference Number, {invoice}-{service id}-{YYYYMMDD}
    qr.py       the encrypted QR payload printed on the invoice
    payload.py  ERPNext invoice -> NRS JSON
    client.py   NrsApiAdapter: the validate -> sign flow against an
                NRS-shaped API; provider adapters subclass it and only
                add authentication and URLs

Pure functions (irn, qr, payload) are unit-tested without a bench.
"""
