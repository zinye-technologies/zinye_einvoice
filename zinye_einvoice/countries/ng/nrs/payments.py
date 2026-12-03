"""Payment status of cleared Nigerian invoices, kept in step with NRS.

NRS records whether each signed invoice is PENDING, PARTIAL or PAID
(PATCH /api/v1/invoice/update/{irn}). When a Payment Entry against a cleared
Sales Invoice is submitted or cancelled, the invoice's new status is sent in
a background job. A failure never blocks the payment: it is logged, the
invoice keeps its last NRS status, and Update NRS Payment Status on the form
sends it again.

Payment Entries are followed as they happen. A Journal Entry against the
invoice and a credit note against it are queued the same way. Anything else
that changes what is still owed (Payment Reconciliation, unreconciling, a
manual fix) is caught by an hourly sweep (sweep_payment_statuses), which only
runs on sites that send to NRS (hooks.py einvoice_scheduled_jobs).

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


def _queue(names):
	"""Queue an NRS update for each cleared Sales Invoice among ``names``."""
	for name in sorted({n for n in names if n}):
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


def payment_entry_changed(doc, method=None):
	"""Payment Entry on_submit / on_cancel: the Sales Invoices it pays."""
	if not _site_sends_to_nrs():
		return
	_queue(
		ref.reference_name
		for ref in (doc.get("references") or [])
		if ref.reference_doctype == "Sales Invoice"
	)


def journal_entry_changed(doc, method=None):
	"""Journal Entry on_submit / on_cancel: the Sales Invoices its rows settle."""
	if not _site_sends_to_nrs():
		return
	_queue(
		row.reference_name
		for row in (doc.get("accounts") or [])
		if row.get("reference_type") == "Sales Invoice"
	)


def credit_note_changed(doc, method=None):
	"""Sales Invoice on_submit / on_cancel: a credit note lowers (or, cancelled,
	restores) what is owed on the invoice it is against."""
	if not doc.get("is_return") or not doc.get("return_against") or not _site_sends_to_nrs():
		return
	_queue([doc.return_against])


SWEEP_BATCH = 500


def sweep_payment_statuses():
	"""Hourly (NRS sites only): send the payment status of every cleared,
	not yet fully paid invoice whose status changed since it was last sent."""
	if not _site_sends_to_nrs():
		return []
	rows = frappe.get_all(
		"Sales Invoice",
		filters={
			"docstatus": 1,
			"is_return": 0,
			"custom_nrs_irn": ["is", "set"],
			"custom_reporting_status": "reported",
		},
		or_filters=[[FIELD, "is", "not set"], [FIELD, "!=", nrs_codes.PAYMENT_PAID]],
		fields=["name", "grand_total", "outstanding_amount", FIELD],
		order_by="modified desc",
		limit_page_length=SWEEP_BATCH,
	)
	changed = [r.name for r in rows if needs_update(r.grand_total, r.outstanding_amount, r.get(FIELD))]
	_queue(changed)
	return sorted(set(changed))


def label_for(grand_total, outstanding):
	status, paid = status_for(grand_total, outstanding)
	return f"{status} {paid:.2f}" if status == nrs_codes.PAYMENT_PARTIAL else status


def needs_update(grand_total, outstanding, stored):
	"""Would sync_payment_status send something? (PENDING is never sent.)"""
	status, _paid = status_for(grand_total, outstanding)
	if status not in nrs_codes.PAYMENT_UPDATE_STATUSES:
		return False
	return (stored or "") != label_for(grand_total, outstanding)


def sync_payment_status(invoice_name, force=False):
	"""Send the invoice's current payment status to NRS when it changed."""
	from zinye_einvoice.core.provider_settings import get_active_provider_settings
	from zinye_einvoice.core.registry import get_adapter

	doc = frappe.get_doc("Sales Invoice", invoice_name)
	irn = (doc.get("custom_nrs_irn") or "").strip()
	if not irn or (doc.get("custom_reporting_status") or "").lower() != "reported":
		return None
	status, paid = status_for(doc.grand_total, doc.outstanding_amount)
	label = label_for(doc.grand_total, doc.outstanding_amount)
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
