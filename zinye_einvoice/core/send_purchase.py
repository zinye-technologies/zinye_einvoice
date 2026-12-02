"""Purchase Invoice: the browser's entry points for sending and status.

The work happens in zinye_einvoice.core.send; these keep the method paths the
form and list view call.
"""

import frappe
from frappe import _

from zinye_einvoice.core import send


@frappe.whitelist(methods=["POST"])
def send_einvoice(invoice_name: str):
	"""Send Invoice button: queue it again. The user must be allowed to submit it."""
	return send.send_from_button("Purchase Invoice", invoice_name)


@frappe.whitelist(methods=["POST"])
def bulk_send_invoices(invoices: list | str):
	"""List view action: submit drafts and queue submitted invoices."""
	return send.bulk_send("Purchase Invoice", invoices)


@frappe.whitelist(methods=["POST"])
def get_document_status(invoice_name: str):
	"""Status button on Purchase Invoice. The user must be able to open the invoice."""
	from zinye_einvoice.core.permissions import load_invoice
	from zinye_einvoice.core.verify_token import fetch_document_status

	doc = load_invoice("Purchase Invoice", invoice_name, "read")
	try:
		return fetch_document_status(doc)
	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "E-Invoice Document Status Error")
		frappe.throw(_("Failed to fetch document status: {0}").format(str(e)))
