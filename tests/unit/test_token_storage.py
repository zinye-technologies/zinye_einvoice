"""Access tokens live only in Redis (site-prefixed), never in the database,
and provider responses saved for diagnostics have secrets blanked out."""

import json
import pathlib

import frappe

from tests.fake_frappe import store
from zinye_einvoice.core import base, provider_settings

ROOT = pathlib.Path(__file__).resolve().parents[2]
SETTINGS_JSON = ROOT / "zinye_einvoice/e_invoice/doctype/e_invoice_settings/e_invoice_settings.json"


def _adapter(name="ACME-FLICK"):
	settings = store.add("E-Invoice Settings", name, company="Acme", provider="Flick Network L.L.C")
	return base.BaseAdapter(settings, profile=object())


def test_token_is_cached_and_not_written_to_the_database():
	adapter = _adapter()
	adapter.set_cached_token("secret-token", expires_in_sec=600)

	assert adapter.get_cached_token() == "secret-token"
	assert adapter.get_valid_token() == "secret-token"
	assert frappe.db.writes == []
	assert "last_access_token" not in store.docs[("E-Invoice Settings", "ACME-FLICK")]


def test_cache_key_is_per_settings_row_and_per_site():
	_adapter("ROW-A").set_cached_token("token-a")
	_adapter("ROW-B").set_cached_token("token-b")

	keys = set(frappe.cache().data)
	assert "test.local|einvoice_token:ROW-A" in keys
	assert "test.local|einvoice_token:ROW-B" in keys
	assert _adapter("ROW-A").get_cached_token() == "token-a"


def test_token_ttl_is_passed_to_redis():
	_adapter().set_cached_token("t", expires_in_sec=120)
	assert frappe.cache().ttl["test.local|einvoice_token:ACME-FLICK"] == 120


def test_clear_cached_token_forgets_token_and_expiry():
	adapter = _adapter()
	adapter.set_cached_token("t")

	base.clear_cached_token("ACME-FLICK")

	assert adapter.get_cached_token() is None
	assert frappe.cache().get_value("einvoice_token_expiry:ACME-FLICK") is None


def test_settings_doctype_has_no_plain_text_token_field():
	meta = json.loads(SETTINGS_JSON.read_text())
	fieldnames = {f["fieldname"] for f in meta["fields"]}
	assert "last_access_token" not in fieldnames
	assert "last_access_token" not in meta["field_order"]
	# every credential is a Password field
	types = {f["fieldname"]: f["fieldtype"] for f in meta["fields"]}
	for field in ("api_key", "client_secret", "api_secret", "password", "private_key",
	              "certificate_passphrase", "webhook_secret"):
		assert types[field] == "Password", field


def test_saved_responses_are_redacted():
	settings = store.add("E-Invoice Settings", "ROW")
	provider_settings.save_last_response(
		settings,
		"last_test_response",
		{
			"access_token": "a",
			"data": {"refresh_token": "r", "Authorization": "Bearer x", "id": 7},
			"items": [{"apiKey": "k", "name": "ok"}],
		},
	)
	saved = json.loads(store.docs[("E-Invoice Settings", "ROW")]["last_test_response"])
	assert saved["access_token"] == "***redacted***"
	assert saved["data"]["refresh_token"] == "***redacted***"
	assert saved["data"]["Authorization"] == "***redacted***"
	assert saved["data"]["id"] == 7
	assert saved["items"][0]["apiKey"] == "***redacted***"
	assert saved["items"][0]["name"] == "ok"
