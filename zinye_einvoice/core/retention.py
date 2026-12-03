"""Keep e-invoice records for as long as the country's law requires.

ERPNext already refuses to delete a submitted invoice, and
validation.block_cancel_if_reported stops an invoice that reached the tax
authority from being cancelled (and so deleted). What could still be deleted
are the records around it: the attachments this app saved on the invoice
(the payload that was signed, the provider's XML and PDF) and the E-Invoice
Success Log. This module refuses those deletions while the invoice is inside
its country's retention period (BaseProfile.record_retention_years; Nigeria
6 years). Countries without a period set are not restricted.

The app's own code replaces a file (a refetched XML, for example) inside
``replacing_files()``, which this guard lets through.
"""

from contextlib import contextmanager

import frappe
from frappe import _

INVOICE_DOCTYPES = ("Sales Invoice", "Purchase Invoice")
REACHED_AUTHORITY = ("reported", "pending")
# File names this app attaches to an invoice (core/base.py, core/attach.py)
APP_FILE_MARKERS = ("_payload.json", "Submitted-XML-file ", "Submitted-PDF-file ")
FLAG = "einvoice_replacing_files"


@contextmanager
def replacing_files():
	previous = frappe.flags.get(FLAG)
	frappe.flags[FLAG] = True
	try:
		yield
	finally:
		frappe.flags[FLAG] = previous


def is_app_file(file_name):
	name = file_name or ""
	return any(marker in name for marker in APP_FILE_MARKERS)


def years_kept(company):
	"""The company's country's retention period in years, or None."""
	from zinye_einvoice.core.registry import get_profile

	try:
		return get_profile(company).record_retention_years
	except Exception:
		frappe.clear_last_message()
		return None


def retained_until(posting_date, years):
	"""The first day the record may be deleted: ``years`` after the end of the
	year it was issued in (records are kept for whole tax years)."""
	issued = frappe.utils.getdate(posting_date)
	return issued.replace(year=issued.year + years + 1, month=1, day=1)


def must_keep(invoice):
	"""(True, until) if this invoice's records are still inside the period."""
	reporting = (invoice.get("custom_reporting_status") or "").strip().lower()
	signed = invoice.get("custom_nrs_irn") or reporting in REACHED_AUTHORITY
	if not signed or not invoice.get("posting_date"):
		return False, None
	years = years_kept(invoice.get("company"))
	if not years:
		return False, None
	until = retained_until(invoice.get("posting_date"), years)
	return frappe.utils.getdate() < until, until


def _invoice(doctype, name):
	fields = ["company", "posting_date", "custom_reporting_status"]
	if frappe.get_meta(doctype).has_field("custom_nrs_irn"):
		fields.append("custom_nrs_irn")
	return frappe.db.get_value(doctype, name, fields, as_dict=True)


def _refuse(what, invoice_name, until):
	frappe.throw(
		_(
			"{0} belongs to e-invoice {1}, which must be kept until {2} by law. It cannot be deleted before then."
		).format(what, invoice_name, frappe.utils.formatdate(until)),
		title=_("Record must be kept"),
	)


def file_on_trash(doc, method=None):
	"""File on_trash: keep the e-invoice attachments of a signed invoice."""
	if frappe.flags.get(FLAG) or doc.get("attached_to_doctype") not in INVOICE_DOCTYPES:
		return
	if not is_app_file(doc.get("file_name")):
		return
	invoice = _invoice(doc.attached_to_doctype, doc.attached_to_name)
	if not invoice:
		return
	keep, until = must_keep(invoice)
	if keep:
		_refuse(_("File {0}").format(doc.get("file_name")), doc.attached_to_name, until)


def success_log_on_trash(doc, method=None):
	"""E-Invoice Success Log on_trash: keep it as long as its invoice."""
	name = doc.get("invoice_number")
	if not name:
		return
	for doctype in INVOICE_DOCTYPES:
		if frappe.db.exists(doctype, name):
			invoice = _invoice(doctype, name)
			keep, until = must_keep(invoice)
			if keep:
				_refuse(_("E-Invoice Success Log {0}").format(doc.name), name, until)
			return
