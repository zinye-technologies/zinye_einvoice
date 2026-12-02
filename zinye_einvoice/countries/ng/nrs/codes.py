"""NRS code lists and API paths.

SOURCE: NRS MBS API v1.1 as quoted by secondary sources (the NRS developer
docs only render in a browser). Every value here is marked (verify) until it
has been checked against https://einvoice.nrs.gov.ng/docs with a sandbox
account; they are kept in this one file so that check is a one-file edit.
The live lists are also served by the API under /api/v1/invoice/resources/.
"""

# ---- API paths (verify) ---------------------------------------------------
VALIDATE_PATH = "/api/v1/invoice/validate"  # POST invoice JSON -> 200 when valid
SIGN_PATH = "/api/v1/invoice/sign"  # POST invoice JSON -> 201 when cleared (signed)
CONFIRM_PATH = "/api/v1/invoice/confirm/{irn}"  # GET -> 200 when NRS has the IRN
DOWNLOAD_PATH = "/api/v1/invoice/download/{irn}"  # GET the signed invoice
UPDATE_PATH = "/api/v1/invoice/update/{irn}"  # PATCH payment status
ENTITY_PATH = "/api/v1/entity/{business_id}"  # GET the taxpayer entity (auth check)

# ---- invoice type codes (UNCL1001, verify) --------------------------------
INVOICE_TYPE_INVOICE = "380"
INVOICE_TYPE_CREDIT_NOTE = "381"
INVOICE_TYPE_DEBIT_NOTE = "383"

# ---- invoice kinds ----------------------------------------------------------
INVOICE_KINDS = ("B2B", "B2G", "B2C")
DEFAULT_INVOICE_KIND = "B2B"

# ---- payment status (verify) ----------------------------------------------
PAYMENT_PENDING = "PENDING"
PAYMENT_PAID = "PAID"

# ---- tax categories ---------------------------------------------------------
# Internal UNCL5305 code (what Item Tax Template > VAT Category holds) -> NRS
# tax category id. (verify the ids, especially exempt.)
TAX_CATEGORY_IDS = {
	"S": "STANDARD_VAT",
	"Z": "ZERO_VAT",
	"E": "VAT_EXEMPT",
	"O": "NOT_SUBJECT_TO_VAT",
}
STANDARD_VAT_RATE = 7.5

# ---- default payment means (UNCL4461: 30 = credit transfer) ----------------
DEFAULT_PAYMENT_MEANS = "30"

# ---- invoice status (from the confirm endpoint) -> custom_reporting_status --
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
