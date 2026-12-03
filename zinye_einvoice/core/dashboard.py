"""E-Invoice Dashboard: the invoices that need someone, worst first.

An invoice needs attention when:

    Failed     the provider refused it, or the retries ran out
    Rejected   the provider accepted it but the tax authority turned it down
    Stuck      Queued or Sending past its stale time, or Retrying more than
               send.STALE_MINUTES after its retry time (the every-minute
               sweep should have picked it up; a stopped worker or
               scheduler is the usual cause)
    Retrying   a temporary failure, tried again at custom_einvoice_next_retry

Every list goes through frappe.get_list, so a user only sees invoices they
may read. The Retry button calls the same whitelisted send methods as the
invoice form, which check write permission.
"""

import frappe

from zinye_einvoice.core import send

# Order on the dashboard: the reason a person must act on first comes first.
REASONS = ("Failed", "Rejected", "Stuck", "Retrying")
FIELDS = (
	"name",
	"company",
	"posting_date",
	"grand_total",
	"currency",
	"modified",
	"custom_einvoice_status",
	"custom_reporting_status",
	"custom_einvoice_last_error",
	"custom_einvoice_next_retry",
)
PARTY_FIELD = {"Sales Invoice": "customer_name", "Purchase Invoice": "supplier_name"}
ERROR_PREVIEW = 300


def attention_reason(row, now):
	"""Why this submitted invoice needs attention, or None."""
	status = row.get("custom_einvoice_status") or ""
	reporting = (row.get("custom_reporting_status") or "").strip().lower()
	if status == send.STATUS_FAILED:
		return "Failed"
	if reporting in send.REJECTED_REPORTING_STATUSES:
		return "Rejected"
	if status in (send.STATUS_QUEUED, send.STATUS_SENDING):
		due = row.get("custom_einvoice_next_retry")
		if due and frappe.utils.get_datetime(due) < now:
			return "Stuck"
		return None
	if status == send.STATUS_RETRYING:
		due = row.get("custom_einvoice_next_retry")
		late = frappe.utils.add_to_date(now, minutes=-send.STALE_MINUTES)
		if due and frappe.utils.get_datetime(due) < late:
			return "Stuck"  # its retry time passed long ago: the sweep is not running
		return "Retrying"
	return None


def worst_first(items):
	"""By reason (REASONS order), newest change first within a reason."""
	items = sorted(items, key=lambda i: str(i.get("modified") or ""), reverse=True)
	return sorted(items, key=lambda i: REASONS.index(i["reason"]))


def _candidates(doctype, limit):
	or_filters = [
		[doctype, "custom_einvoice_status", "in", (send.STATUS_FAILED, send.STATUS_RETRYING)],
		[doctype, "custom_einvoice_status", "in", (send.STATUS_QUEUED, send.STATUS_SENDING)],
		[doctype, "custom_reporting_status", "in", send.REJECTED_REPORTING_STATUSES],
	]
	return frappe.get_list(
		doctype,
		filters={"docstatus": 1},
		or_filters=or_filters,
		fields=[*FIELDS, f"{PARTY_FIELD[doctype]} as party"],
		order_by="modified desc",
		limit_page_length=limit,
	)


@frappe.whitelist()
def needs_attention(limit: int = 50):
	"""Failed, rejected, stuck and retrying invoices, worst first."""
	limit = max(1, min(int(limit or 50), 200))
	now = frappe.utils.now_datetime()
	out = []
	for doctype in send.INVOICE_DOCTYPES:
		if not frappe.get_meta(doctype).has_field("custom_einvoice_status"):
			continue
		for row in _candidates(doctype, limit):
			reason = attention_reason(row, now)
			if not reason:
				continue
			error = (row.get("custom_einvoice_last_error") or "").strip()
			out.append(
				{
					"doctype": doctype,
					"name": row.name,
					"party": row.get("party"),
					"company": row.company,
					"posting_date": str(row.posting_date or ""),
					"grand_total": row.grand_total,
					"currency": row.currency,
					"modified": str(row.modified or ""),
					"reason": reason,
					"status": row.get("custom_einvoice_status"),
					"reporting_status": row.get("custom_reporting_status"),
					"next_retry": str(row.get("custom_einvoice_next_retry") or ""),
					"error": error[:ERROR_PREVIEW],
				}
			)
	return worst_first(out)[:limit]
