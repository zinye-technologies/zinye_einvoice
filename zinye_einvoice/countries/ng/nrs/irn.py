"""Invoice Reference Number (IRN): ``{InvoiceNumber}-{ServiceID}-{YYYYMMDD}``.

Example: ``INV001-94ND90NR-20240611``. The sender builds it, so it is known
before anything is sent: the app stores it on the invoice first and every
retry sends the same IRN. NRS rejects a second invoice with an IRN it already
has, which is what makes a retry after a lost response safe.

The invoice-number part is alphanumeric (the dash is the IRN's own
separator), so ERPNext names lose their punctuation:
``ACC-SINV-2026-00001`` -> ``ACCSINV202600001`` (NRS: "no special characters").
The service ID is the 8-character code NRS issues when the taxpayer (or its
integrator) is enabled on MBS.
"""

import datetime
import re

SERVICE_ID_LENGTH = 8
IRN_PATTERN = re.compile(r"^[A-Za-z0-9]+-[A-Za-z0-9]{8}-\d{8}$")


class IrnError(ValueError):
	pass


def invoice_number_part(invoice_number):
	"""ERPNext document name -> the IRN's invoice-number part (alphanumeric only)."""
	part = "".join(c for c in (invoice_number or "") if c.isascii() and c.isalnum())
	if not part:
		raise IrnError(f"Invoice number {invoice_number!r} has no letters or digits to build an IRN from.")
	return part


def clean_service_id(service_id):
	value = (service_id or "").strip().upper()
	if len(value) != SERVICE_ID_LENGTH or not value.isalnum():
		raise IrnError(
			f"The NRS Service ID must be {SERVICE_ID_LENGTH} letters or digits (got {service_id!r})."
		)
	return value


def date_part(value):
	"""posting_date as stored by Frappe (date, datetime or 'YYYY-MM-DD') -> 'YYYYMMDD'."""
	if isinstance(value, datetime.datetime):
		value = value.date()
	if isinstance(value, datetime.date):
		return value.strftime("%Y%m%d")
	try:
		return datetime.date.fromisoformat(str(value)[:10]).strftime("%Y%m%d")
	except ValueError:
		raise IrnError(f"Invoice date {value!r} is not a date.")


def build_irn(invoice_number, service_id, invoice_date):
	irn = f"{invoice_number_part(invoice_number)}-{clean_service_id(service_id)}-{date_part(invoice_date)}"
	if len(irn) > MAX_LENGTH:
		raise IrnError(f"IRN {irn!r} is longer than {MAX_LENGTH} characters.")
	return irn


MAX_LENGTH = 80  # NRS invoice schema limit


def is_valid_irn(irn):
	return bool(IRN_PATTERN.match(irn or ""))
