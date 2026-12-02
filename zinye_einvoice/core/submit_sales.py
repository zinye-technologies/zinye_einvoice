"""Sales Invoice: the browser's entry points for sending.

The work happens in zinye_einvoice.core.send; these keep the method paths the
form and list view call.
"""

import frappe

from zinye_einvoice.core import send


@frappe.whitelist(methods=["POST"])
def send_einvoice(invoice_name: str):
	"""Send Invoice button: queue it again. The user must be allowed to submit it."""
	return send.send_from_button("Sales Invoice", invoice_name)


@frappe.whitelist(methods=["POST"])
def bulk_send_invoices(invoices: list | str):
	"""List view action: submit drafts and queue submitted invoices."""
	return send.bulk_send("Sales Invoice", invoices)
