"""Background sending (zinye_einvoice.core.send): queueing, retries, statuses,
and never sending an invoice twice."""

import datetime
import sys
import types

import frappe
import pytest
import requests

from tests.fake_frappe import NOW, store
from zinye_einvoice.core import permissions, provider_settings, registry, send, validation
from zinye_einvoice.core.standards import BaseProfile

SI = "Sales Invoice"


class FakeAdapter:
	AUTO_FETCH_DOCUMENTS_ON_SUBMIT = True
	DOCUMENT_FETCH_RETRY_ATTEMPTS = 1

	def __init__(self):
		self.outcomes = []  # what each submit returns: (status, body) or an exception
		self.sent = []

	def submit_invoice(self, doctype, doc):
		self.sent.append(doc.name)
		outcome = self.outcomes.pop(0)
		if isinstance(outcome, Exception):
			raise outcome
		return outcome

	def parse_submit_response(self, status_code, response):
		ok = status_code in (200, 201)
		return {
			"success": ok,
			"document_id": response.get("id") if ok else None,
			"reporting_status": response.get("reporting_status") if ok else None,
		}


@pytest.fixture
def adapter(monkeypatch):
	adapter = FakeAdapter()
	settings = frappe._dict(participant_id="0208:0123456749")
	monkeypatch.setattr(provider_settings, "is_einvoice_enabled", lambda company: company == "Acme")
	monkeypatch.setattr(provider_settings, "get_active_provider_settings", lambda company: settings)
	monkeypatch.setattr(registry, "get_adapter", lambda s: adapter)
	monkeypatch.setattr(registry, "get_profile", lambda company: BaseProfile())
	monkeypatch.setattr(validation, "success_log", lambda **kwargs: None)
	monkeypatch.setattr(
		permissions, "load_invoice", lambda doctype, name, ptype="read": frappe.get_doc(doctype, name)
	)

	attach = types.ModuleType("zinye_einvoice.core.attach")
	attach.fetched = []
	attach.attach_document_xml = lambda doctype, name: attach.fetched.append(("xml", name))
	attach.attach_document_pdf = lambda doctype, name: attach.fetched.append(("pdf", name))
	monkeypatch.setitem(sys.modules, "zinye_einvoice.core.attach", attach)
	adapter.attach = attach
	return adapter


def invoice(name="SINV-0001", **fields):
	values = {
		"company": "Acme",
		"docstatus": 1,
		"custom_einvoice_status": "Not Submitted",
		"custom_document_id": None,
		"custom_einvoice_attempts": 0,
	}
	values.update(fields)
	return store.add(SI, name, **values)


def enqueued_names():
	return [kwargs["name"] for _method, kwargs in frappe.calls.enqueued]


# ---------------------------------------------------------------- pure helpers
@pytest.mark.parametrize(
	"value, expected",
	[(None, False), ("", False), ("  ", False), ("Not Submitted", False), ("abc-123", True)],
)
def test_has_document_id(value, expected):
	assert send.has_document_id(value) is expected


@pytest.mark.parametrize(
	"status_code, expected",
	[
		(None, False),
		(400, False),
		(401, False),
		(422, False),
		(408, True),
		(429, True),
		(500, True),
		(503, True),
	],
)
def test_retryable_http_statuses(status_code, expected):
	assert send.is_retryable(status_code=status_code) is expected


def test_network_errors_are_retryable_other_errors_are_not():
	assert send.is_retryable(exc=requests.ConnectionError("down"))
	assert send.is_retryable(exc=requests.Timeout("slow"))
	assert not send.is_retryable(exc=ValueError("bad tax id"))


def test_retry_schedule_runs_out():
	delays = [send.retry_delay_minutes(n) for n in range(1, len(send.RETRY_DELAYS_MINUTES) + 2)]
	assert delays[:-1] == list(send.RETRY_DELAYS_MINUTES)
	assert delays[-1] is None


def test_failure_text_is_capped():
	text = send.describe_failure(500, {"error": "x" * 5000})
	assert text.startswith("HTTP 500: ")
	assert len(text) == send.ERROR_TEXT_LIMIT


# ---------------------------------------------------------------- queueing
def test_submit_only_queues(adapter):
	doc = invoice()
	send.queue_invoice(doc)

	assert doc.custom_einvoice_status == "Queued"
	assert adapter.sent == []  # nothing sent during the user's request
	method, kwargs = frappe.calls.enqueued[0]
	assert method == "zinye_einvoice.core.send.process_invoice"
	assert kwargs["job_id"] == "einvoice-send::test.local::Sales Invoice::SINV-0001"
	assert kwargs["deduplicate"] and kwargs["enqueue_after_commit"]
	assert kwargs["now"] is False


def test_submit_skips_companies_without_einvoicing(adapter):
	doc = invoice(company="Other Co")
	send.queue_invoice(doc)
	assert doc.custom_einvoice_status == "Not Submitted"
	assert frappe.calls.enqueued == []


def test_inline_mode_for_tests_and_debugging(adapter):
	frappe.conf.einvoice_send_inline = 1
	send.queue_invoice(invoice())
	assert frappe.calls.enqueued[0][1]["now"] is True


# ---------------------------------------------------------------- the worker
def test_success_stores_result_and_fetches_documents(adapter):
	doc = invoice()
	adapter.outcomes = [(201, {"id": "DOC-1", "reporting_status": "pending"})]

	send.process_invoice(SI, doc.name)

	assert doc.custom_einvoice_status == "Success"
	assert doc.custom_document_id == "DOC-1"
	assert doc.custom_reporting_status == "pending"
	assert doc.custom_einvoice_attempts == 1
	assert doc.custom_einvoice_last_error is None
	assert adapter.attach.fetched == [("xml", doc.name), ("pdf", doc.name)]


def test_missing_reporting_status_reads_pending(adapter):
	doc = invoice()
	adapter.outcomes = [(200, {"id": "DOC-1"})]
	send.process_invoice(SI, doc.name)
	assert doc.custom_reporting_status == "pending"


def test_temporary_failure_schedules_a_retry(adapter):
	doc = invoice()
	adapter.outcomes = [(503, {"error": "maintenance"})]

	send.process_invoice(SI, doc.name)

	assert doc.custom_einvoice_status == "Retrying"
	assert doc.custom_einvoice_next_retry == NOW + datetime.timedelta(minutes=1)
	assert "HTTP 503" in doc.custom_einvoice_last_error
	assert adapter.attach.fetched == []


def test_network_error_schedules_a_retry(adapter):
	doc = invoice()
	adapter.outcomes = [requests.ConnectionError("connection refused")]

	send.process_invoice(SI, doc.name)

	assert doc.custom_einvoice_status == "Retrying"
	assert "ConnectionError" in doc.custom_einvoice_last_error
	assert frappe.calls.errors  # traceback in the Error Log


def test_rejected_invoice_fails_without_retry(adapter):
	doc = invoice()
	adapter.outcomes = [(422, {"error": "BR-CO-15 total mismatch"})]

	send.process_invoice(SI, doc.name)

	assert doc.custom_einvoice_status == "Failed"
	assert doc.custom_einvoice_next_retry is None
	assert "BR-CO-15" in doc.custom_einvoice_last_error


def test_build_error_fails_without_retry(adapter):
	doc = invoice()
	adapter.outcomes = [frappe.ValidationError("Customer has no tax ID")]
	send.process_invoice(SI, doc.name)
	assert doc.custom_einvoice_status == "Failed"
	assert "Customer has no tax ID" in doc.custom_einvoice_last_error


def test_gives_up_after_the_last_retry(adapter):
	doc = invoice(custom_einvoice_attempts=len(send.RETRY_DELAYS_MINUTES))
	adapter.outcomes = [(503, {})]
	send.process_invoice(SI, doc.name)
	assert doc.custom_einvoice_status == "Failed"
	assert doc.custom_einvoice_attempts == len(send.RETRY_DELAYS_MINUTES) + 1


def test_backoff_grows_with_each_attempt(adapter):
	doc = invoice(custom_einvoice_attempts=2)
	adapter.outcomes = [(503, {})]
	send.process_invoice(SI, doc.name)
	assert doc.custom_einvoice_next_retry == NOW + datetime.timedelta(minutes=send.RETRY_DELAYS_MINUTES[2])


# ---------------------------------------------------------------- never twice
def test_accepted_invoice_is_never_sent_again(adapter):
	doc = invoice(custom_einvoice_status="Success", custom_document_id="DOC-1")
	send.process_invoice(SI, doc.name)
	assert adapter.sent == []


def test_invoice_with_a_document_id_is_never_sent_again(adapter):
	doc = invoice(custom_einvoice_status="Retrying", custom_document_id="DOC-1")
	send.process_invoice(SI, doc.name)
	assert adapter.sent == []


def test_upstream_placeholder_id_does_not_block_sending(adapter):
	doc = invoice(custom_document_id="Not Submitted")
	adapter.outcomes = [(201, {"id": "DOC-1"})]
	send.process_invoice(SI, doc.name)
	assert adapter.sent == [doc.name]


def test_a_second_worker_leaves_a_locked_invoice_alone(adapter):
	doc = invoice()
	with send._InvoiceLock(SI, doc.name) as locked:
		assert locked
		send.process_invoice(SI, doc.name)
	assert adapter.sent == []


def test_lock_is_released_after_a_failure(adapter):
	doc = invoice()
	adapter.outcomes = [requests.Timeout("slow"), (201, {"id": "DOC-1"})]
	send.process_invoice(SI, doc.name)
	send.process_invoice(SI, doc.name)
	assert doc.custom_einvoice_status == "Success"


def test_cancelled_invoice_is_not_sent(adapter):
	doc = invoice(docstatus=2)
	send.process_invoice(SI, doc.name)
	assert adapter.sent == []


# ---------------------------------------------------------------- scheduler
def test_sweep_requeues_due_retries_and_lost_jobs(adapter):
	invoice(
		"DUE",
		custom_einvoice_status="Retrying",
		custom_einvoice_next_retry=NOW - datetime.timedelta(minutes=1),
	)
	invoice(
		"LATER",
		custom_einvoice_status="Retrying",
		custom_einvoice_next_retry=NOW + datetime.timedelta(minutes=5),
	)
	invoice(
		"LOST",
		custom_einvoice_status="Sending",
		custom_einvoice_next_retry=NOW - datetime.timedelta(minutes=1),
	)
	invoice(
		"FRESH",
		custom_einvoice_status="Queued",
		custom_einvoice_next_retry=NOW + datetime.timedelta(minutes=14),
	)
	invoice("DONE", custom_einvoice_status="Success", custom_document_id="DOC-9")
	invoice("GAVE UP", custom_einvoice_status="Failed")

	send.retry_due_invoices()

	assert enqueued_names() == ["DUE", "LOST"]


def test_queued_and_sending_invoices_are_picked_up_if_their_job_is_lost(adapter):
	doc = invoice()
	send.queue_invoice(doc)
	assert doc.custom_einvoice_next_retry == NOW + datetime.timedelta(minutes=send.STALE_MINUTES)
	assert send.STALE_MINUTES * 60 > send.LOCK_SECONDS


# ---------------------------------------------------------------- buttons
def test_send_button_requeues_a_failed_invoice(adapter):
	doc = invoice(
		custom_einvoice_status="Failed", custom_einvoice_attempts=6, custom_einvoice_last_error="boom"
	)

	result = send.send_from_button(SI, doc.name)

	assert result == {"queued": True, "status": "Queued"}
	assert doc.custom_einvoice_attempts == 0
	assert doc.custom_einvoice_last_error is None
	assert enqueued_names() == [doc.name]


@pytest.mark.parametrize(
	"fields",
	[
		{"custom_einvoice_status": "Success", "custom_document_id": "DOC-1"},
		{"custom_einvoice_status": "Sending"},
		{"custom_einvoice_status": "Queued"},
		{
			"custom_einvoice_status": "Queued",
			"custom_einvoice_next_retry": NOW + datetime.timedelta(minutes=1),
		},
		{"docstatus": 0},
	],
)
def test_send_button_refuses(adapter, fields):
	doc = invoice(**fields)
	with pytest.raises(frappe.ValidationError):
		send.send_from_button(SI, doc.name)
	assert frappe.calls.enqueued == []


@pytest.mark.parametrize("status", ["Queued", "Sending"])
def test_send_button_requeues_a_stuck_invoice(adapter, status):
	"""Its job was lost (stale time passed): the dashboard's Retry sends it again."""
	doc = invoice(
		custom_einvoice_status=status, custom_einvoice_next_retry=NOW - datetime.timedelta(minutes=1)
	)
	assert send.send_from_button(SI, doc.name) == {"queued": True, "status": "Queued"}
	assert enqueued_names() == [doc.name]


def test_bulk_send(adapter):
	submitted = []
	draft = invoice("DRAFT", docstatus=0)
	draft["submit"] = lambda: submitted.append("DRAFT")
	invoice("FAILED", custom_einvoice_status="Failed")
	invoice("DONE", custom_einvoice_status="Success", custom_document_id="DOC-1")
	invoice("OTHER", company="Other Co")
	invoice("BUSY", custom_einvoice_status="Sending")

	result = send.bulk_send(SI, '["DRAFT", "FAILED", "DONE", "OTHER", "BUSY"]')

	assert result["success"] == ["DRAFT", "FAILED"]
	assert result["skipped"] == ["DONE", "OTHER"]
	assert [f.split(" : ")[0] for f in result["failed"]] == ["BUSY"]
	assert submitted == ["DRAFT"]  # its on_submit hook queues it
	assert enqueued_names() == ["FAILED"]


def test_send_button_sends_a_new_document_after_rejection(adapter):
	doc = invoice(
		custom_einvoice_status="Success", custom_document_id="DOC-1", custom_reporting_status="rejected"
	)

	send.send_from_button(SI, doc.name)

	assert doc.custom_einvoice_status == "Queued"
	assert doc.custom_document_id is None
	assert doc.custom_reporting_status is None
	assert "DOC-1" in doc.custom_einvoice_last_error

	adapter.outcomes = [(201, {"id": "DOC-2"})]
	send.process_invoice(SI, doc.name)
	assert doc.custom_document_id == "DOC-2"


# ---------------------------------------------------------------- countries that send sales only
def test_purchase_invoices_are_not_queued_where_the_country_does_not_send_them(adapter, monkeypatch):
	from zinye_einvoice.countries.ng.profile import NgProfile

	monkeypatch.setattr(registry, "get_profile", lambda company: NgProfile())
	doc = store.add(
		"Purchase Invoice", "PINV-0001", company="Acme", docstatus=1, custom_einvoice_status="Not Submitted"
	)
	send.queue_invoice(doc)
	assert doc.custom_einvoice_status == "Not Submitted"
	assert frappe.calls.enqueued == []
	with pytest.raises(frappe.ValidationError):
		send.requeue(doc)
