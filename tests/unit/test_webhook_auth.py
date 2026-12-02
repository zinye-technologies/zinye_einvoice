"""Guest webhook listeners: who may call them, what a refused call costs, and
that an accepted call only touches the matched company's invoices."""

import json

import frappe
import pytest

from tests.fake_frappe import Request, store
from zinye_einvoice.core import provider_settings, webhook_auth

SETTINGS = "E-Invoice Settings"
FLICK = "Flick Network L.L.C"


def _row(name, provider=FLICK, company="Acme", key="key-acme", enabled=1, **fields):
	passwords = {"webhook_listener_key": key}
	if "webhook_secret" in fields:
		passwords["webhook_secret"] = fields.pop("webhook_secret")
	fields.setdefault("custom_environment", "Production")
	return store.add(SETTINGS, name, provider=provider, company=company, enabled=enabled,
	                 participant_id=f"pid-{name}", passwords=passwords, **fields)


def _post(body, key=None, headers=None):
	frappe.request = Request(json.dumps(body) if not isinstance(body, (bytes, str)) else body, headers)
	frappe.form_dict = frappe._dict({"key": key} if key else {})


def _logs():
	return store.inserted.get("E-Invoice Webhook Log", [])


# ---------------------------------------------------------------- shared helpers
def test_listener_url_carries_the_rows_key():
	settings = _row("ROW")
	url = webhook_auth.listener_url("/api/method/x.listener", settings, event="outgoing-document")
	assert url == "https://tenant.example.com/api/method/x.listener?event=outgoing-document&key=key-acme"
	assert webhook_auth.without_key(url) == "https://tenant.example.com/api/method/x.listener"


def test_listener_url_reads_a_key_typed_on_an_unsaved_doc():
	settings = frappe._dict(webhook_listener_key="fresh-key")
	assert webhook_auth.listener_url("/l", settings).endswith("?key=fresh-key")


def test_url_key_matches_only_its_own_enabled_row():
	_row("ACME", key="key-acme")
	_row("GLOBEX", company="Globex", key="key-globex")
	_row("OFF", company="Initech", key="key-off", enabled=0)
	_row("OTHER", provider="A-Cube", company="Umbrella", key="key-other")

	assert webhook_auth.settings_for_url_key(FLICK, "key-globex").company == "Globex"
	assert webhook_auth.settings_for_url_key(FLICK, "key-acme").company == "Acme"
	assert webhook_auth.settings_for_url_key(FLICK, "key-off") is None  # disabled row
	assert webhook_auth.settings_for_url_key(FLICK, "key-other") is None  # other provider
	assert webhook_auth.settings_for_url_key(FLICK, "nope") is None
	assert webhook_auth.settings_for_url_key(FLICK, "") is None


def test_rejected_calls_write_nothing_and_log_once_an_hour():
	for _ in range(50):
		result = webhook_auth.reject("some_listener", "bad key")
	assert result == {"acknowledged": False}
	assert frappe.local.response["http_status_code"] == 401
	assert _logs() == []
	assert len(frappe.calls.errors) == 1
	assert webhook_auth.rejected_count("some_listener") == 50


def test_oversized_body_is_refused_before_reading():
	frappe.request = Request(b"x" * (webhook_auth.MAX_BODY_BYTES + 1))
	assert webhook_auth.check_body_size() is False
	assert frappe.local.response["http_status_code"] == 413


def test_log_body_is_capped_and_tagged_with_company():
	settings = _row("ROW")
	webhook_auth.log_webhook(settings, webhook_response="x" * (webhook_auth.LOG_BODY_CHARS + 500))
	log = _logs()[0]
	assert len(log.webhook_response) < webhook_auth.LOG_BODY_CHARS + 100
	assert log.webhook_response.endswith("[truncated]")
	assert log.company == "Acme"
	assert log.participant_id == "pid-ROW"


def test_invoice_lookup_is_limited_to_the_company():
	store.add("Sales Invoice", "SI-ACME", company="Acme", custom_document_id="DOC-1")
	store.add("Sales Invoice", "SI-GLOBEX", company="Globex", custom_document_id="DOC-2")
	assert webhook_auth.invoice_for_document("DOC-1", "Acme") == ("Sales Invoice", "SI-ACME")
	assert webhook_auth.invoice_for_document("DOC-2", "Acme") == (None, None)
	assert webhook_auth.invoice_for_document(None, "Acme") == (None, None)


def test_saved_responses_hide_listener_keys():
	settings = store.add(SETTINGS, "ROW")
	provider_settings.save_last_response(
		settings, "last_webhook_subscribe_response",
		{"endpoint": "https://t.example.com/api/method/l?event=x&key=s3cret", "note": "ok"},
	)
	saved = store.docs[(SETTINGS, "ROW")]["last_webhook_subscribe_response"]
	assert "s3cret" not in saved
	assert "key=***redacted***" in saved


def test_settings_doctype_hides_webhook_fields_from_accounts_manager():
	import pathlib

	meta = json.loads(
		(pathlib.Path(__file__).resolve().parents[2]
		 / "zinye_einvoice/e_invoice/doctype/e_invoice_settings/e_invoice_settings.json").read_text()
	)
	levels = {f["fieldname"]: f.get("permlevel", 0) for f in meta["fields"]}
	assert levels["webhook_url"] == levels["webhook_secret"] == levels["webhook_listener_key"] == 1
	level1 = [p for p in meta["permissions"] if p.get("permlevel") == 1]
	assert [p["role"] for p in level1] == ["System Manager"]


# ---------------------------------------------------------------- listeners
@pytest.fixture
def flick_ae():
	from zinye_einvoice.countries.ae.providers.flick import adapter

	return adapter


FLICK_BODY = {"event": "document.reporting.reported", "data": {"document_id": "DOC-1"}}


def test_flick_listener_refuses_a_call_without_the_key(flick_ae):
	_row("ACME")
	store.add("Sales Invoice", "SI-1", company="Acme", custom_document_id="DOC-1")

	_post(FLICK_BODY)
	assert flick_ae.flick_webhook_listener() == {"acknowledged": False}
	_post(FLICK_BODY, key="guess")
	assert flick_ae.flick_webhook_listener() == {"acknowledged": False}

	assert frappe.local.response["http_status_code"] == 401
	assert _logs() == []
	assert frappe.calls.enqueued == []


def test_flick_listener_refreshes_only_the_matched_companys_invoice(flick_ae):
	_row("ACME", key="key-acme")
	_row("GLOBEX", company="Globex", key="key-globex")
	store.add("Sales Invoice", "SI-ACME", company="Acme", custom_document_id="DOC-1")

	# Globex's key cannot make Acme's invoice move
	_post(FLICK_BODY, key="key-globex")
	assert flick_ae.flick_webhook_listener()["acknowledged"] is True
	assert frappe.calls.enqueued == []
	assert _logs()[-1].company == "Globex"

	_post(FLICK_BODY, key="key-acme")
	flick_ae.flick_webhook_listener()
	method, kwargs = frappe.calls.enqueued[-1]
	assert method == "zinye_einvoice.core.status_sync.refresh_invoice_status"
	assert kwargs["invoice_name"] == "SI-ACME"


def test_flick_oman_listener_needs_the_key_too():
	from zinye_einvoice.countries.om.providers.flick import adapter

	_row("OM", company="Muscat Co", key="key-om")
	store.add("Sales Invoice", "SI-OM", company="Muscat Co", custom_document_id="DOC-9")

	_post({"data": {"id": "DOC-9"}})
	assert adapter.flick_om_webhook_listener()["acknowledged"] is False

	_post({"data": {"id": "DOC-9"}}, key="key-om")
	assert adapter.flick_om_webhook_listener()["acknowledged"] is True
	assert frappe.calls.enqueued[-1][1]["invoice_name"] == "SI-OM"


def test_acube_belgium_listener_needs_the_key_and_passes_the_row_on():
	from zinye_einvoice.countries.be.providers.acube import adapter

	_row("BE", provider="A-Cube", company="Brussels BV", key="key-be")
	body = {"document_id": "D1", "success": True}

	_post(body)
	frappe.form_dict["event"] = "outgoing-document"
	assert adapter.acube_webhook_listener() == {"acknowledged": False}
	assert frappe.calls.enqueued == []

	_post(body, key="key-be")
	frappe.form_dict["event"] = "outgoing-document"
	assert adapter.acube_webhook_listener() == {"acknowledged": True}
	method, kwargs = frappe.calls.enqueued[-1]
	assert method.endswith("be.providers.acube.adapter.process_webhook")
	assert kwargs["settings_name"] == "BE"


def test_acube_uae_listener_refuses_bad_token_without_logging():
	from zinye_einvoice.countries.ae.providers.acube import adapter

	_row("AE", provider="A-Cube", company="Dubai LLC", base_url="https://ae.api.acubeapi.com",
	     webhook_secret="tok-ae")
	body = {"eventType": "document.delivered", "documentId": "D7"}

	_post(body, headers={"X-Acube-Token": "wrong"})
	assert adapter.acube_webhook_listener() == {"acknowledged": False}
	assert _logs() == []

	_post(body, headers={"X-Acube-Token": "tok-ae"})
	assert adapter.acube_webhook_listener() == {"acknowledged": True}
	assert _logs()[-1].company == "Dubai LLC"
	assert frappe.calls.enqueued[-1][1]["settings_name"] == "AE"


def test_kgrn_listener_accepts_the_url_key():
	from zinye_einvoice.countries.ae.providers.kgrn import adapter

	_row("KG", provider=adapter.PROVIDER, company="Sharjah LLC", key="key-kg", webhook_secret="bearer-kg")
	body = {"InvoiceID": "INV-1"}  # not an AP event: logged and acknowledged only

	_post(body, headers={"X-KGRN-Event": "ping"})
	assert adapter.kgrn_ap_listener() == {"acknowledged": False}
	assert _logs() == []

	_post(body, key="key-kg", headers={"X-KGRN-Event": "ping"})
	assert adapter.kgrn_ap_listener() == {"acknowledged": True}
	assert _logs()[-1].company == "Sharjah LLC"

	# the Bearer route still works where the header reaches the app
	_post(body, headers={"X-KGRN-Event": "ping", "Authorization": "Bearer bearer-kg"})
	assert adapter.kgrn_ap_listener() == {"acknowledged": True}
