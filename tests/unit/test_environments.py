"""Sandbox and production credentials on one E-Invoice Settings row
(core/environments.py): the Environment decides which set an adapter sees,
and a test environment can never reach production."""

import sys
import types

import frappe
import pytest

from tests.fake_frappe import ValidationError, _dict, store
from zinye_einvoice.core import environments as env
from zinye_einvoice.core.base import BaseAdapter
from zinye_einvoice.countries.ae.providers.kgrn.adapter import LIVE_URL, UAT_URL, KgrnAdapter
from zinye_einvoice.countries.ng.providers.nrs_mbs.adapter import NrsMbsAdapter


class Row(_dict):
	"""An E-Invoice Settings doc: Password fields read through get_password."""

	def get_password(self, fieldname, raise_exception=True):
		return self.get(fieldname)

	def set(self, key, value):
		self[key] = value

	def db_set(self, fieldname, value=None, **kwargs):
		self.written = (fieldname, value)


def _row(environment, **fields):
	return Row(
		name="ROW-1",
		company="Acme",
		provider="NRS MBS (direct)",
		custom_environment=environment,
		base_url="https://live.example",
		api_key="live-key",
		api_secret="live-secret",
		custom_nrs_public_key="LIVE-PUB",
		custom_nrs_certificate="LIVE-CERT",
		custom_nrs_service_id="LIVE1234",
		custom_nrs_business_id="live-biz",
		custom_sandbox_nrs_service_id="TEST1234",
		custom_sandbox_nrs_business_id="test-biz",
		sandbox_base_url="https://sandbox.example",
		sandbox_api_key="test-key",
		sandbox_api_secret="test-secret",
		custom_sandbox_nrs_public_key="TEST-PUB",
		custom_sandbox_nrs_certificate="TEST-CERT",
		**fields,
	)


def test_sandbox_fieldnames():
	assert env.sandbox_fieldname("api_key") == "sandbox_api_key"
	assert env.sandbox_fieldname("custom_nrs_public_key") == "custom_sandbox_nrs_public_key"


@pytest.mark.parametrize("environment", ["Sandbox", "Pre-Production", "", None, "production"])
def test_anything_but_production_is_a_test_environment(environment):
	assert env.is_test_environment(environment)


def test_production_is_not_a_test_environment():
	assert not env.is_test_environment("Production")


@pytest.mark.parametrize(
	"environment, expected",
	[
		("Sandbox", ("https://sandbox.example", "test-key", "test-secret", "TEST-PUB", "TEST-CERT")),
		("Pre-Production", ("https://sandbox.example", "test-key", "test-secret", "TEST-PUB", "TEST-CERT")),
		("Production", ("https://live.example", "live-key", "live-secret", "LIVE-PUB", "LIVE-CERT")),
	],
)
def test_the_adapter_sees_the_keys_of_the_environment(environment, expected):
	adapter = NrsMbsAdapter(_row(environment), profile=object())
	s = adapter.settings
	assert (
		adapter.get_base_url(),
		s.get_password("api_key"),
		s.api_secret,
		s.get("custom_nrs_public_key"),
		adapter._password("custom_nrs_certificate"),
	) == expected
	# NRS IDs differ per MBS mode; the row's own fields are shared
	test = environment != "Production"
	assert s.custom_nrs_service_id == ("TEST1234" if test else "LIVE1234")
	assert s.get("custom_nrs_business_id") == ("test-biz" if test else "live-biz")
	assert s.name == "ROW-1" and s.company == "Acme"


def test_sandbox_never_falls_back_to_production_keys():
	row = _row("Sandbox")
	row.sandbox_api_key = None
	row.sandbox_base_url = None
	adapter = NrsMbsAdapter(row, profile=object())
	assert adapter.settings.get_password("api_key", raise_exception=False) is None
	assert adapter.get_base_url() == ""
	with pytest.raises(ValidationError):
		adapter.get_auth_headers()


def test_writes_go_to_the_active_environment():
	row = _row("Sandbox")
	view = env.settings_for_environment(row, NrsMbsAdapter)
	view.api_key = "new-test-key"
	view.webhook_uuid = "w-1"  # not per environment
	view.db_set("base_url", "https://sandbox2.example")
	assert row.sandbox_api_key == "new-test-key" and row.api_key == "live-key"
	assert row.webhook_uuid == "w-1"
	assert row.written == ("sandbox_base_url", "https://sandbox2.example")


def test_wrapping_twice_is_harmless():
	row = _row("Sandbox")
	view = env.settings_for_environment(row, NrsMbsAdapter)
	assert env.settings_for_environment(view) is view
	assert NrsMbsAdapter(view, profile=object()).settings is view


def test_switching_environment_switches_the_keys():
	row = _row("Sandbox")
	adapter = NrsMbsAdapter(row, profile=object())
	assert adapter.settings.api_key == "test-key"
	row.custom_environment = "Production"
	assert adapter.settings.api_key == "live-key"


def test_other_adapters_have_no_nrs_fields():
	row = _row("Sandbox")
	view = env.settings_for_environment(row, BaseAdapter)
	assert view.get("custom_nrs_public_key") == "LIVE-PUB"  # not a per-environment field there
	assert view.custom_nrs_service_id == "LIVE1234"
	assert view.api_key == "test-key"


def test_effective_base_url_of_a_list_row():
	row = _dict(
		custom_environment="Sandbox",
		base_url="https://ae.api.acubeapi.com",
		sandbox_base_url="https://ae-sandbox.api.acubeapi.com/",
	)
	assert env.effective_base_url(row) == "https://ae-sandbox.api.acubeapi.com"
	row.custom_environment = "Production"
	row.base_url_override = "https://ae.override.example"
	assert env.effective_base_url(row) == "https://ae.override.example"


# ---------------------------------------------------------------- safety checks
def _kgrn(environment, **fields):
	return Row(provider="KGRN Chartered Accountants", custom_environment=environment, **fields)


def test_a_production_address_on_sandbox_is_refused():
	with pytest.raises(ValidationError, match="production address"):
		env.check_environment_urls(_kgrn("Sandbox", sandbox_base_url=LIVE_URL), KgrnAdapter)


def test_a_sandbox_address_on_production_is_refused():
	with pytest.raises(ValidationError, match="sandbox address"):
		env.check_environment_urls(_kgrn("Production", base_url=UAT_URL + "/"), KgrnAdapter)


def test_matching_addresses_pass():
	env.check_environment_urls(_kgrn("Sandbox", sandbox_base_url=UAT_URL, base_url=LIVE_URL), KgrnAdapter)
	env.check_environment_urls(_kgrn("Production", sandbox_base_url=UAT_URL, base_url=LIVE_URL), KgrnAdapter)


def test_nrs_sandbox_url_on_production_is_refused():
	row = _row("Production")
	row.base_url = "https://sandbox.einvoice.nrs.gov.ng"
	with pytest.raises(ValidationError):
		env.check_environment_urls(row, NrsMbsAdapter)


def test_same_keys_in_both_sets_are_reported():
	row = _row("Production")
	fields = env.environment_fields(adapter_class=NrsMbsAdapter)
	assert env.same_credentials(row, fields) == []
	row.sandbox_api_key = "live-key"
	assert env.same_credentials(row, fields) == ["api_key"]


def test_kgrn_declares_both_addresses():
	assert KgrnAdapter.BASE_URLS["Production"] == LIVE_URL
	assert env.known_urls(KgrnAdapter, test=True) == {UAT_URL}


def test_provider_defaults_give_both_addresses(monkeypatch):
	from zinye_einvoice.core import registry

	monkeypatch.setattr(registry, "adapter_class_for", lambda company, provider: KgrnAdapter)
	defaults = registry.get_provider_defaults("Acme", "KGRN Chartered Accountants", "Production")
	assert defaults["production_base_url"] == LIVE_URL
	assert defaults["sandbox_base_url"] == UAT_URL
	assert defaults["base_url"] == LIVE_URL
	assert defaults["requires_ip_whitelist"] is False


# ---------------------------------------------------------------- NRS key file
def test_sandbox_crypto_keys_file_is_split_too():
	row = _row("Sandbox")
	row.custom_sandbox_nrs_public_key = '{"public_key": "SBX-PUB", "certificate": "SBX-CERT"}'
	NrsMbsAdapter.prepare_settings(row)
	assert (row.custom_sandbox_nrs_public_key, row.custom_sandbox_nrs_certificate) == ("SBX-PUB", "SBX-CERT")
	assert (row.custom_nrs_public_key, row.custom_nrs_certificate) == ("LIVE-PUB", "LIVE-CERT")


# ---------------------------------------------------------------- existing rows
class _Meta:
	PASSWORDS = frozenset({"api_key", "api_secret", "client_secret", "password", "private_key",
	                       "certificate_passphrase", "custom_nrs_certificate"})

	def has_field(self, fieldname):
		return True

	def get_field(self, fieldname):
		bare = fieldname.replace("sandbox_", "")
		return _dict(fieldtype="Password" if bare in self.PASSWORDS else "Data")


@pytest.fixture
def passwords(monkeypatch):
	"""frappe.utils.password backed by a dict; the meta knows every field."""
	vault = {}
	module = types.ModuleType("frappe.utils.password")
	module.get_decrypted_password = lambda dt, name, field, raise_exception=True: vault.get((name, field))
	module.set_encrypted_password = lambda dt, name, pwd, field: vault.__setitem__((name, field), pwd)
	monkeypatch.setitem(sys.modules, "frappe.utils.password", module)
	monkeypatch.setattr(frappe, "get_meta", lambda doctype: _Meta())
	monkeypatch.setattr(frappe.db, "has_column", lambda doctype, column: True, raising=False)
	from zinye_einvoice.core import registry

	monkeypatch.setattr(registry, "adapter_class_for", lambda company, provider: NrsMbsAdapter)
	return vault


def test_existing_sandbox_rows_get_their_keys_copied_once(passwords):
	store.add("E-Invoice Settings", "LIVE-TEST", company="Zinye", provider="NRS MBS (direct)",
	          custom_environment="Sandbox", environments_split=0,
	          base_url="https://sandbox.einvoice.nrs.gov.ng", custom_nrs_public_key="PUB")
	store.add("E-Invoice Settings", "PROD", company="Other", provider="NRS MBS (direct)",
	          custom_environment="Production", environments_split=0, base_url="https://live.example")
	passwords[("LIVE-TEST", "api_key")] = "k"
	passwords[("LIVE-TEST", "custom_nrs_certificate")] = "CERT"

	assert env.split_existing_rows() == ["LIVE-TEST", "PROD"]

	row = store.docs[("E-Invoice Settings", "LIVE-TEST")]
	assert row.sandbox_base_url == "https://sandbox.einvoice.nrs.gov.ng"
	assert row.custom_sandbox_nrs_public_key == "PUB"
	assert passwords[("LIVE-TEST", "sandbox_api_key")] == "k"
	assert passwords[("LIVE-TEST", "custom_sandbox_nrs_certificate")] == "CERT"
	# the main fields are left as they were
	assert row.base_url == "https://sandbox.einvoice.nrs.gov.ng" and passwords[("LIVE-TEST", "api_key")] == "k"
	# a Production row has nothing to copy
	assert store.docs[("E-Invoice Settings", "PROD")].get("sandbox_base_url") is None
	assert row.environments_split == 1

	# second run: nothing left to do, and a cleared sandbox field stays cleared
	row.sandbox_base_url = None
	assert env.split_existing_rows() == []
	assert row.sandbox_base_url is None


def test_a_sandbox_value_already_there_is_kept(passwords):
	store.add("E-Invoice Settings", "R", company="Zinye", provider="NRS MBS (direct)",
	          custom_environment="Sandbox", environments_split=0,
	          base_url="https://old.example", sandbox_base_url="https://kept.example")
	env.split_existing_rows()
	assert store.docs[("E-Invoice Settings", "R")].sandbox_base_url == "https://kept.example"


def test_a_fresh_install_without_the_environment_column_is_skipped(passwords, monkeypatch):
	monkeypatch.setattr(frappe.db, "has_column", lambda doctype, column: column != "custom_environment")
	store.add("E-Invoice Settings", "R", custom_environment="Sandbox", environments_split=0)
	assert env.split_existing_rows() == []
