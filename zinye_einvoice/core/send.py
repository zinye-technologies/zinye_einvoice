"""Sending invoices to the provider in the background.

Submitting a Sales or Purchase Invoice only queues it (``queue_invoice``, the
on_submit hook). A background worker sends it (``process_invoice``), so a
slow or unreachable provider never holds up the user's submit or a web worker
shared by every tenant on the bench.

Status on the invoice (custom_einvoice_status):

    Not Submitted  never sent (the field default)
    Queued         waiting for a worker
    Sending        a worker is talking to the provider right now
    Retrying       a temporary failure (network, timeout, HTTP 408/425/429/5xx);
                   custom_einvoice_next_retry says when it is tried again
    Failed         a permanent failure (validation error, HTTP 4xx), or the
                   retries ran out; custom_einvoice_last_error says why
    Success        the provider accepted it; custom_reporting_status then
                   follows the tax authority (status_sync.py, webhooks)

An invoice is never sent twice: a worker takes a Redis lock per invoice, and
an invoice that already has a provider document ID is left alone.
"""

import json

import frappe
from frappe import _

INVOICE_DOCTYPES = ("Sales Invoice", "Purchase Invoice")

STATUS_NOT_SUBMITTED = "Not Submitted"
STATUS_QUEUED = "Queued"
STATUS_SENDING = "Sending"
STATUS_RETRYING = "Retrying"
STATUS_FAILED = "Failed"
STATUS_SUCCESS = "Success"

# Status values from which the user (or bulk send) may send again
SENDABLE_STATUSES = ("", STATUS_NOT_SUBMITTED, STATUS_FAILED, STATUS_RETRYING)
# custom_reporting_status values after which the Send button sends a new document
REJECTED_REPORTING_STATUSES = ("failed", "rejected")

# Minutes to wait before retry 1, 2, 3, ...; after the last one it is Failed.
RETRY_DELAYS_MINUTES = (1, 5, 15, 60, 180)
RETRYABLE_HTTP_STATUSES = (408, 425, 429)
LOCK_SECONDS = 600
# A Queued / Sending invoice still in that state this long lost its job (a
# worker restart); the sweep queues it again. Must exceed LOCK_SECONDS.
STALE_MINUTES = 15
SWEEP_BATCH_SIZE = 50
ERROR_TEXT_LIMIT = 1000


# ---------------------------------------------------------------- pure helpers
def has_document_id(value):
	"""Upstream gave custom_document_id the default "Not Submitted"; that is not an ID."""
	value = (value or "").strip()
	return bool(value) and value != STATUS_NOT_SUBMITTED


def is_retryable(status_code=None, exc=None):
	"""Would trying again later plausibly succeed?"""
	if exc is not None:
		import requests

		return isinstance(exc, (requests.ConnectionError, requests.Timeout))
	if not status_code:
		return False
	return status_code in RETRYABLE_HTTP_STATUSES or status_code >= 500


def retry_delay_minutes(attempt):
	"""Delay before the next try after ``attempt`` failed, or None when retries ran out."""
	if 1 <= attempt <= len(RETRY_DELAYS_MINUTES):
		return RETRY_DELAYS_MINUTES[attempt - 1]
	return None


def describe_failure(status_code=None, response=None, exc=None):
	if exc is not None:
		text = f"{type(exc).__name__}: {exc}"
	else:
		body = response if isinstance(response, str) else json.dumps(response, default=str)
		text = f"HTTP {status_code}: {body}"
	return text[:ERROR_TEXT_LIMIT]


# ---------------------------------------------------------------- queueing
def _job_id(doctype, name):
	return f"einvoice-send::{frappe.local.site}::{doctype}::{name}"


def _run_inline():
	"""Send in the request itself: tests, and sites that opt in with
	``bench --site <site> set-config einvoice_send_inline 1`` (debugging)."""
	return bool(frappe.flags.in_test or frappe.conf.get("einvoice_send_inline"))


def enqueue_send(doctype, name):
	frappe.enqueue(
		"zinye_einvoice.core.send.process_invoice",
		queue="short",
		timeout=300,
		job_id=_job_id(doctype, name),
		deduplicate=True,
		enqueue_after_commit=True,
		now=_run_inline(),
		doctype=doctype,
		name=name,
	)


def _set_status(doctype, name, status, **fields):
	values = {"custom_einvoice_status": status, **fields}
	frappe.db.set_value(doctype, name, values, update_modified=False)


def queue_invoice(doc, method=None):
	"""on_submit hook for Sales and Purchase Invoice."""
	from zinye_einvoice.core.provider_settings import is_einvoice_enabled

	if doc.doctype not in INVOICE_DOCTYPES or not is_einvoice_enabled(doc.company):
		return
	if not country_sends(doc):
		return
	if has_document_id(doc.get("custom_document_id")):
		return
	fields = {
		"custom_einvoice_status": STATUS_QUEUED,
		"custom_einvoice_attempts": 0,
		"custom_einvoice_next_retry": _stale_after(),
		"custom_einvoice_last_error": None,
	}
	frappe.db.set_value(doc.doctype, doc.name, fields, update_modified=False)
	for fieldname, value in fields.items():
		setattr(doc, fieldname, value)  # the form shows "Queued" right after submit
	enqueue_send(doc.doctype, doc.name)


def country_sends(doc):
	"""Does the company's country send this kind of invoice at all?"""
	from zinye_einvoice.core.registry import get_profile

	return doc.doctype in get_profile(doc.company).sent_doctypes


def _stale_after():
	"""custom_einvoice_next_retry while Queued / Sending: when the sweep may
	assume the job was lost. While Retrying it is the retry time itself."""
	return frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=STALE_MINUTES)


def is_stale(doc):
	"""Queued / Sending past its stale time: its job was lost. Sending it again
	is safe; the worker's lock and the document ID check stop a double send."""
	if (doc.get("custom_einvoice_status") or "") not in (STATUS_QUEUED, STATUS_SENDING):
		return False
	due = doc.get("custom_einvoice_next_retry")
	return bool(due) and frappe.utils.get_datetime(due) < frappe.utils.now_datetime()


def requeue(doc):
	"""Send again on request (button, bulk send): resets the retry count."""
	if doc.docstatus != 1:
		frappe.throw(_("Submit the invoice first."))
	if not country_sends(doc):
		frappe.throw(_("{0}s are not sent for e-invoicing in this company's country.").format(doc.doctype))
	status = doc.get("custom_einvoice_status") or ""
	reporting = (doc.get("custom_reporting_status") or "").lower()
	accepted = status == STATUS_SUCCESS or has_document_id(doc.get("custom_document_id"))
	fields = {
		"custom_einvoice_attempts": 0,
		"custom_einvoice_next_retry": _stale_after(),
		"custom_einvoice_last_error": None,
	}
	if accepted and reporting in REJECTED_REPORTING_STATUSES:
		# The tax authority turned the provider's document down: send a new one.
		# The old ID is kept in the error text, the webhooks stop matching it.
		fields.update(
			custom_document_id=None,
			custom_reporting_status=None,
			custom_einvoice_last_error=_("Sent again after document {0} was {1}.").format(
				doc.get("custom_document_id") or "-", reporting
			),
		)
	elif accepted:
		frappe.throw(_("{0} was already accepted by the provider.").format(doc.name))
	elif status not in SENDABLE_STATUSES and not is_stale(doc):
		frappe.throw(_("{0} is already queued or being sent.").format(doc.name))
	_set_status(doc.doctype, doc.name, STATUS_QUEUED, **fields)
	enqueue_send(doc.doctype, doc.name)


# ---------------------------------------------------------------- the worker
class _InvoiceLock:
	"""Redis lock shared by every worker of the bench (all hosts use the same
	Redis cache), so two workers never send the same invoice."""

	def __init__(self, doctype, name):
		cache = frappe.cache()
		self.cache = cache
		self.key = cache.make_key(f"einvoice_send_lock::{doctype}::{name}")
		self.acquired = False

	def __enter__(self):
		self.acquired = bool(self.cache.set(self.key, 1, nx=True, ex=LOCK_SECONDS))
		return self.acquired

	def __exit__(self, *exc):
		if self.acquired:
			self.cache.delete(self.key)
		return False


def process_invoice(doctype, name):
	"""Background job: send one invoice, then record success, retry or failure."""
	if doctype not in INVOICE_DOCTYPES:
		return
	with _InvoiceLock(doctype, name) as locked:
		if not locked:
			return  # another worker has it
		_process_locked(doctype, name)


def _process_locked(doctype, name):
	row = frappe.db.get_value(
		doctype,
		name,
		["docstatus", "custom_einvoice_status", "custom_document_id", "custom_einvoice_attempts"],
		as_dict=True,
	)
	if not row or row.docstatus != 1:
		return
	if row.custom_einvoice_status == STATUS_SUCCESS or has_document_id(row.custom_document_id):
		return  # already accepted: never send twice

	attempt = int(row.custom_einvoice_attempts or 0) + 1
	_set_status(
		doctype,
		name,
		STATUS_SENDING,
		custom_einvoice_attempts=attempt,
		custom_einvoice_next_retry=_stale_after(),
	)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit (the form shows "Sending" meanwhile)

	doc = frappe.get_doc(doctype, name)
	try:
		status_code, response, parsed = send_now(doc)
	except Exception as exc:
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), f"E-Invoice Send Error - {name}")
		_record_failure(doctype, name, attempt, describe_failure(exc=exc), is_retryable(exc=exc))
		return

	if parsed.get("success"):
		return
	_record_failure(
		doctype,
		name,
		attempt,
		describe_failure(status_code, response),
		is_retryable(status_code=status_code),
	)


def _record_failure(doctype, name, attempt, error, retryable):
	delay = retry_delay_minutes(attempt) if retryable else None
	if delay is not None:
		next_retry = frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=delay)
		_set_status(
			doctype,
			name,
			STATUS_RETRYING,
			custom_einvoice_next_retry=next_retry,
			custom_einvoice_last_error=error,
		)
	else:
		_set_status(
			doctype,
			name,
			STATUS_FAILED,
			custom_einvoice_next_retry=None,
			custom_einvoice_last_error=error,
		)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit


# ---------------------------------------------------------------- one send
def send_now(doc):
	"""Build and send ``doc`` through the company's provider, and on success
	store the result on the invoice. Returns (status_code, response, parsed)
	where parsed is the adapter's parse_submit_response() dict. Raises on
	errors before or during the HTTP call; the caller decides about retries."""
	from zinye_einvoice.core.attach import attach_document_pdf, attach_document_xml
	from zinye_einvoice.core.provider_settings import get_active_provider_settings
	from zinye_einvoice.core.registry import get_adapter

	settings = get_active_provider_settings(doc.company)
	adapter = get_adapter(settings)

	status_code, response = adapter.submit_invoice(doc.doctype, doc)
	response_text = (
		json.dumps(response, indent=4, default=str) if isinstance(response, (dict, list)) else str(response)
	)
	parsed = adapter.parse_submit_response(status_code, response) or {}

	doc.db_set("custom_submit_response", response_text, update_modified=False)
	if not parsed.get("success"):
		return status_code, response, parsed

	reporting_status = parsed.get("reporting_status") or "pending"
	values = {
		"custom_einvoice_status": STATUS_SUCCESS,
		"custom_reporting_status": reporting_status,
		"custom_einvoice_next_retry": None,
		"custom_einvoice_last_error": None,
	}
	if parsed.get("document_id"):
		values["custom_document_id"] = parsed["document_id"]
	frappe.db.set_value(doc.doctype, doc.name, values, update_modified=False)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit (accepted: never lose this)

	_success_log(settings, doc, parsed, response_text)

	if getattr(adapter, "AUTO_FETCH_DOCUMENTS_ON_SUBMIT", True):
		attempts = max(1, getattr(adapter, "DOCUMENT_FETCH_RETRY_ATTEMPTS", 1))
		delay = getattr(adapter, "DOCUMENT_FETCH_RETRY_DELAY_SECONDS", 0)
		for fetch, label in ((attach_document_xml, "XML"), (attach_document_pdf, "PDF")):
			_fetch_document(fetch, label, doc, attempts, delay)

	return status_code, response, parsed


def _fetch_document(fetch, label, doc, attempts, delay):
	"""XML / PDF right after acceptance. Best effort: status_sync attaches
	whatever is still missing later."""
	import time

	for attempt in range(1, attempts + 1):
		messages_before = len(frappe.local.message_log)
		try:
			fetch(doc.doctype, doc.name)
			return
		except Exception:
			del frappe.local.message_log[messages_before:]
			if attempt == attempts:
				frappe.log_error(frappe.get_traceback(), f"E-Invoice {label} Fetch Error")
			elif delay:
				time.sleep(delay)


def _success_log(settings, doc, parsed, response_text):
	from zinye_einvoice.core.validation import success_log

	try:
		success_log(
			title="E-Invoice Submitted Successfully",
			document_id=parsed.get("document_id"),
			participant_id=settings.participant_id,
			invoice_number=doc.name,
			reporting_status=parsed.get("reporting_status") or "pending",
			exchange_status=parsed.get("exchange_status"),
			status=STATUS_SUCCESS,
			submit_response=response_text,
		)
	except Exception:
		frappe.log_error(frappe.get_traceback(), "E-Invoice Success Log Error")


# ---------------------------------------------------------------- scheduler
def retry_due_invoices():
	"""Every minute (hooks.py): queue invoices whose retry time has come, and
	Queued / Sending invoices whose job was lost (worker restart). The job ID,
	the lock and the document-ID check keep this from ever sending twice."""
	now = frappe.utils.now_datetime()
	for doctype in INVOICE_DOCTYPES:
		names = frappe.get_all(
			doctype,
			filters={
				"docstatus": 1,
				"custom_einvoice_status": ["in", [STATUS_QUEUED, STATUS_SENDING, STATUS_RETRYING]],
				"custom_einvoice_next_retry": ["<=", now],
			},
			pluck="name",
			order_by="custom_einvoice_next_retry asc",
			limit=SWEEP_BATCH_SIZE,
		)
		for name in names:
			enqueue_send(doctype, name)


# ---------------------------------------------------------------- buttons
def send_from_button(doctype, invoice_name):
	from zinye_einvoice.core.permissions import load_invoice

	doc = load_invoice(doctype, invoice_name, "submit")
	requeue(doc)
	return {"queued": True, "status": frappe.db.get_value(doctype, invoice_name, "custom_einvoice_status")}


def bulk_send(doctype, invoices):
	"""Submit drafts (their on_submit hook queues them) and queue submitted
	invoices that were not accepted yet. Returns names per outcome."""
	from zinye_einvoice.core.permissions import load_invoice
	from zinye_einvoice.core.provider_settings import is_einvoice_enabled

	if isinstance(invoices, str):
		invoices = frappe.parse_json(invoices)

	result = {"success": [], "skipped": [], "failed": []}
	for name in invoices:
		try:
			doc = load_invoice(doctype, name, "submit")
			if doc.get("custom_einvoice_status") == STATUS_SUCCESS or has_document_id(
				doc.get("custom_document_id")
			):
				result["skipped"].append(name)
				continue
			if not is_einvoice_enabled(doc.company):
				result["skipped"].append(name)
				continue
			if doc.docstatus == 0:
				doc.submit()
			elif doc.docstatus == 1:
				requeue(doc)
			else:
				result["skipped"].append(name)
				continue
			result["success"].append(name)
		except Exception as e:
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), f"E-Invoice Bulk Send Error: {name}")
			result["failed"].append(f"{name} : {e}")
	return result
