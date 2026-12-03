"""NRS code lists and API paths.

SOURCE: the NRS MBS API docs, version 1.1 (https://einvoice.nrs.gov.ng/docs),
read on 2 Dec 2026: Authentication, Resources, System Integrators (IRN, QR,
invoice schema) and Access Point Providers (/validate, /sign, /confirm).
Values still marked (verify) were not on those pages. The live lists are
served by the API under /api/v1/invoice/resources/.
"""

# ---- API paths (docs) ---------------------------------------------------
VALIDATE_PATH = "/api/v1/invoice/validate"  # POST invoice JSON -> {"code": 201, "data": {"ok": true}}
SIGN_PATH = "/api/v1/invoice/sign"  # POST invoice JSON -> {"code": 201, "data": {"ok": true}} = cleared
CONFIRM_PATH = (
	"/api/v1/invoice/confirm/{irn}"  # GET -> 200 with issue_date, payment_status, transmitted, delivered
)
DOWNLOAD_PATH = "/api/v1/invoice/download/{irn}"  # GET the signed invoice
UPDATE_PATH = "/api/v1/invoice/update/{irn}"  # PATCH {"payment_status", "reference", "amount"}
TRANSMIT_PATH = "/api/v1/invoice/transmit/{irn}"  # POST: NRS delivers the signed invoice to the buyer
# Test Auth asks /confirm about an IRN that cannot exist: NRS answers 401/403
# for wrong keys and 404 (or a 4xx about the IRN) once the keys are accepted.
# The public docs list no entity or ping endpoint.
AUTH_CHECK_INVOICE_NO = "AUTHCHECK"
AUTH_CHECK_DATE = "19700101"

# ---- invoice type codes (resources/invoice-types) -------------------------
# NRS's own list, NOT UNCL1001: 380 is the credit note and 381 the invoice.
INVOICE_TYPE_INVOICE = "381"  # Commercial Invoice
INVOICE_TYPE_CREDIT_NOTE = "380"  # Credit Note
INVOICE_TYPE_DEBIT_NOTE = "384"  # Debit Note

# ---- invoice kinds ----------------------------------------------------------
INVOICE_KINDS = ("B2B", "B2G", "B2C")
DEFAULT_INVOICE_KIND = "B2B"

# ---- payment status (PENDING is the default; PARTIAL exists for updates) --
PAYMENT_PENDING = "PENDING"
PAYMENT_PAID = "PAID"
PAYMENT_PARTIAL = "PARTIAL"
PAYMENT_REJECTED = "REJECTED"
# PATCH /update takes only these (sandbox, 3 Dec 2026: PENDING is refused with
# "paymentstatus should be one of paid partial rejected"); every invoice starts PENDING.
PAYMENT_UPDATE_STATUSES = (PAYMENT_PARTIAL, PAYMENT_PAID, PAYMENT_REJECTED)

# ---- tax categories ---------------------------------------------------------
# Internal UNCL5305 code (what Item Tax Template > VAT Category holds) -> NRS
# tax category id (resources/tax-categories). NRS has no "not subject to VAT"
# category, so O is not offered.
TAX_CATEGORY_IDS = {
	"S": "STANDARD_VAT",
	"Z": "ZERO_VAT",
	"E": "EXEMPTED",
}
STANDARD_VAT_RATE = 7.5

# ---- default payment means (UNCL4461: 30 = credit transfer) ----------------
DEFAULT_PAYMENT_MEANS = "30"

# ---- invoice status words -> custom_reporting_status ------------------------
# /confirm answers 200 with the invoice (no status word) once NRS has it.
# "reported" is the app-wide "the tax authority has it" state; for Nigeria it
# means NRS signed (cleared) the invoice.
NRS_STATUS_MAP = {
	"valid": "reported",
	"signed": "reported",
	"approved": "reported",
	"submitted": "pending",
	"pending": "pending",
	"invalid": "rejected",
	"rejected": "rejected",
	"canceled": "cancelled",
	"cancelled": "cancelled",
}
