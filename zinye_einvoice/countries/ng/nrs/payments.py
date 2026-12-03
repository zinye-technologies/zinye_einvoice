"""Payment status of cleared Nigerian invoices, kept in step with NRS.

NRS records whether each signed invoice is PENDING, PARTIAL or PAID
(PATCH /api/v1/invoice/update/{irn}). When a Payment Entry against a cleared
Sales Invoice is submitted or cancelled, the invoice's new status is sent in
a background job. A failure never blocks the payment: it is logged, the
invoice keeps its last NRS status, and Update NRS Payment Status on the form
sends it again.

NRS's update takes PARTIAL, PAID or REJECTED only; an invoice starts
PENDING and cannot be set back to it, so a cancelled payment that leaves
nothing paid sends nothing.
"""

import frappe
from frappe import _

from zinye_einvoice.countries.ng.nrs import codes as nrs_codes

FIELD = "custom_nrs_payment_status"


def status_for(grand_total, outstanding):
	"""(NRS payment status, amount paid) from ERPNext's figures. Works for
	returns too (negative totals)."""
	total = abs(float(grand_total or 0))
	due = abs(float(outstanding or 0))
	if total and due < 0.005:
		return nrs_codes.PAYMENT_PAID, total
	if due >= total - 0.005:
		return nrs_codes.PAYMENT_PENDING, 0.0
	return nrs_codes.PAYMENT_PARTIAL, round(total - due, 2)


def _site_sends_to_nrs():
	return frappe.get_meta("Sales Invoice").has_field(FIELD)


def payment_entry_changed(doc, method=None):
	"""Payment Entry on_submit / on_cancel: queue an NRS update for every
	cleared Sales Invoice it pays."""
	if not _site_sends_to_nrs():
		return
	names = {
		ref.reference_name
		for ref in (doc.get("references") or [])
		if ref.reference_doctype == "Sales Invoice" and ref.reference_name
	}
	for name in sorted(names):
		irn = frappe.db.get_value("Sales Invoice", name, "custom_nrs_irn")
		if not irn:
			continue
		frappe.enqueue(
			"zinye_einvoice.countries.ng.nrs.payments.sync_payment_status",
			queue="short",
			job_id=f"nrs-payment-{name}",
			deduplicate=True,
			enqueue_after_commit=True,
			now=bool(frappe.flags.in_test),
			invoice_name=name,
		)


def sync_payment_status(invoice_name, force=False):
	"""Send the invoice's current payment status to NRS when it changed."""
	from zinye_einvoice.core.provider_settings import get_active_provider_settings
	from zinye_einvoice.core.registry import get_adapter

	doc = frappe.get_doc("Sales Invoice", invoice_name)
	irn = (doc.get("custom_nrs_irn") or "").strip()
	if not irn or (doc.get("custom_reporting_status") or "").lower() != "reported":
		return None
	status, paid = status_for(doc.grand_total, doc.outstanding_amount)
	label = f"{status} {paid:.2f}" if status == nrs_codes.PAYMENT_PARTIAL else status
	if not force and (doc.get(FIELD) or "") == label:
		return label
	if status not in nrs_codes.PAYMENT_UPDATE_STATUSES:
		# Nothing paid (or the payment was cancelled): NRS cannot be set back
		# to PENDING, so there is nothing to send.
		return None

	adapter = get_adapter(get_active_provider_settings(doc.company))
	if not hasattr(adapter, "update_payment_status"):
		return None
	try:
		code, body = adapter.update_payment_status(irn, status, reference=doc.name, amount=paid)
	except Exception:
		frappe.log_error(frappe.get_traceback(), f"NRS Payment Status Error - {doc.name}")
		return None
	if code not in (200, 201, 204):
		frappe.log_error(f"HTTP {code}: {str(body)[:2000]}", f"NRS Payment Status Error - {doc.name}")
		return None
	frappe.db.set_value("Sales Invoice", doc.name, FIELD, label, update_modified=False)
	return label


@frappe.whitelist(methods=["POST"])
def update_nrs_payment_status(invoice_name: str):
	"""Button: send the invoice's payment status to NRS now."""
	from zinye_einvoice.core.permissions import load_invoice

	load_invoice("Sales Invoice", invoice_name, "write")
	label = sync_payment_status(invoice_name, force=True)
	if not label:
		frappe.throw(
			_(
				"NRS was not updated. The invoice must be cleared by NRS first; otherwise see the Error Log (NRS Payment Status Error)."
			)
		)
	return {"payment_status": label}
