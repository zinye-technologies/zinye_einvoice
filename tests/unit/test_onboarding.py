"""Set Up E-Invoicing (core/onboarding.py): keys land in the right
environment's fields, blank keys are kept, secrets never go back to the page,
and every provider's Test Auth answer reads the same."""

import types

import frappe
import pytest

from tests.fake_frappe import ValidationError, _dict, store
from zinye_einvoice.core import onboarding, registry
from zinye_einvoice.countries.ng.profile import NgProfile
from zinye_einvoice.countries.ng.providers.nrs_mbs.adapter import NrsMbsAdapter

NRS = "NRS MBS (direct)"


class SettingsDoc(_dict):
	"""A new or loaded E-Invoice Settings row; save() files it in the store."""

	def is_new(self):
		return not self.get("name")

	def save(self):
		self.saved = self.get("saved", 0) + 1
		self.name = self.get("name") or self.provider_name
		store.docs[("E-Invoice Settings", self.name)] = self
		return self


@pytest.fixture
def site(monkeypatch):
	"""One Nigerian company, the NRS adapter registered, a System Manager."""
	store.add("Company", "Zinye Ltd", country="Nigeria", tax_id="")
	monkeypatch.setattr(registry, "_countries", lambda: {"Nigeria": "x"})
	monkeypatch.setattr(registry, "get_profile", lambda company: NgProfile())
	monkeypatch.setattr(registry, "providers_for_company", lambda company: [NRS])
	monkeypatch.setattr(registry, "adapter_class_for", lambda company, provider: NrsMbsAdapter)
	monkeypatch.setattr(registry, "assert_provider_registered", lambda provider, company=None: None)
	monkeypatch.setattr(frappe, "only_for", lambda role: None, raising=False)
	monkeypatch.setattr(frappe, "new_doc", lambda doctype: SettingsDoc(doctype=doctype), raising=False)
	monkeypatch.setattr(frappe, "clear_last_message", lambda: None, raising=False)

	def get_doc(doctype, name=None):
		return store.docs[(doctype, name)]

	monkeypatch.setattr(frappe, "get_doc", get_doc)
	monkeypatch.setattr(onboarding, "get_outbound_ip", lambda: "91.99.80.15")
	return store


def _row(site, **fields):
	doc = SettingsDoc(
		doctype="E-Invoice Settings", name="Zinye Ltd - NRS", provider_name="Zinye Ltd - NRS",
		company="Zinye Ltd", provider=NRS, enabled=1, use_for_submission=0,
		custom_environment="Sandbox", **fields,
	)
	site.docs[("E-Invoice Settings", doc.name)] = doc
	return doc


def test_first_run_creates_one_row_with_sandbox_keys(site):
	name = onboarding.save(
		"Zinye Ltd", NRS, "Sandbox",
		values={
			"base_url": "https://sandbox.einvoice.nrs.gov.ng",
			"api_key": " k1 ", "api_secret": "s1",
			"custom_nrs_business_id": "biz", "custom_nrs_service_id": "B0B17AB7",
			"custom_nrs_public_key": '{"public_key": "P", "certificate": "C"}',
			"webhook_secret": "ignored",  # not a field the page may set
		},
		tax_id="12345678-0001",
	)
	row = site.docs[("E-Invoice Settings", name)]
	assert name == "Zinye Ltd - NRS MBS (direct)"
	assert (row.sandbox_api_key, row.sandbox_api_secret, row.sandbox_base_url) == (
		"k1", "s1", "https://sandbox.einvoice.nrs.gov.ng",
	)
	assert row.custom_sandbox_nrs_public_key.startswith("{")  # split by prepare_settings on the real save
	assert row.get("api_key") is None and row.get("base_url") is None  # production untouched
	# NRS IDs differ per MBS mode: sandbox copies
	assert row.custom_sandbox_nrs_business_id == "biz" and row.custom_sandbox_nrs_service_id == "B0B17AB7"
	assert row.get("custom_nrs_business_id") is None
	assert row.get("webhook_secret") is None
	assert row.enabled == 1 and not row.get("use_for_submission")
	assert row.trn == "12345678-0001"
	assert site.docs[("Company", "Zinye Ltd")].tax_id == "12345678-0001"


def test_rerun_with_production_fills_the_production_fields_and_keeps_blank_ones(site):
	row = _row(site, sandbox_api_key="k1", api_key="live-old")
	name = onboarding.save("Zinye Ltd", NRS, "Production", values={"api_key": "", "api_secret": "live-s"})
	assert name == row.name and row.saved == 1
	assert row.custom_environment == "Production"
	assert row.api_key == "live-old"  # blank kept it
	assert row.api_secret == "live-s" and row.sandbox_api_key == "k1"


def test_unknown_environment_is_refused(site):
	with pytest.raises(ValidationError):
		onboarding.save("Zinye Ltd", NRS, "Live", values={})


def test_the_row_used_for_submission_is_the_one_edited(site, monkeypatch):
	_row(site)
	other = SettingsDoc(doctype="E-Invoice Settings", name="Second", company="Zinye Ltd", provider=NRS,
	                    enabled=1, use_for_submission=1, custom_environment="Production")
	site.docs[("E-Invoice Settings", "Second")] = other
	monkeypatch.setattr(frappe, "get_all", lambda doctype, filters=None, fields=None, order_by=None: [
		_dict(name="Zinye Ltd - NRS", use_for_submission=0, enabled=1),
		_dict(name="Second", use_for_submission=1, enabled=1),
	])
	assert onboarding.find_row("Zinye Ltd", NRS).name == "Second"


def test_context_shows_whether_keys_are_stored_but_never_the_keys(site):
	_row(site, sandbox_api_key="secret-key", sandbox_base_url="https://sandbox.einvoice.nrs.gov.ng",
	     custom_sandbox_nrs_business_id="biz", custom_nrs_business_id="live-biz",
	     custom_sandbox_nrs_public_key="PUB", api_key="live")
	ctx = onboarding.get_context("Zinye Ltd", NRS, "Sandbox")
	assert ctx["auth_type"] == "api_key"
	assert [f["fieldname"] for f in ctx["fields"]] == ["api_key", "api_secret"]
	assert [f["fieldname"] for f in ctx["provider_fields"]][:2] == ["custom_nrs_business_id", "custom_nrs_service_id"]
	assert ctx["requires_ip_whitelist"] and ctx["server_ip"] == "91.99.80.15"
	assert ctx["base_url"] == "https://sandbox.einvoice.nrs.gov.ng"
	assert ctx["labels"]["tax_id_label"] == "TIN" and ctx["labels"]["uses_peppol"] is False
	stored = ctx["row"]["stored"]
	assert stored["api_key"] is True and stored["api_secret"] is False
	assert stored["custom_nrs_public_key"] is True
	assert stored["custom_nrs_business_id"] == "biz"
	assert "secret-key" not in repr(ctx) and "PUB" not in repr(ctx)

	live = onboarding.get_context("Zinye Ltd", NRS, "Production")
	assert live["row"]["stored"]["api_key"] is True and live["row"]["stored"]["custom_nrs_public_key"] is False
	assert live["row"]["stored"]["custom_nrs_business_id"] == "live-biz"
	assert live["base_url"] == "https://einvoice1.nrs.gov.ng"


def test_context_for_a_new_company_suggests_the_sandbox_address(site):
	ctx = onboarding.get_context("Zinye Ltd", None, None)
	assert ctx["provider"] == NRS and ctx["environment"] == "Sandbox"
	assert ctx["row"] is None and ctx["base_url"] == "https://sandbox.einvoice.nrs.gov.ng"


@pytest.mark.parametrize(
	"result, status, passed",
	[
		({"status": "error", "message": "NRS refused the API key"}, "Failed", False),
		({"status": "success"}, "Passed", True),
		({"http_status": 200, "response": {}}, "Never", True),
		({"http_status": 401, "response": {}}, "Never", False),
		({"ok": True}, None, True),
		(None, "Never", False),
	],
)
def test_test_auth_answers_read_the_same(result, status, passed):
	assert onboarding.test_passed(result, status) is passed


def test_test_connection_turns_an_error_into_a_failed_result(site, monkeypatch):
	_row(site)
	verify = types.ModuleType("zinye_einvoice.core.verify_token")

	def boom(provider_settings=None):
		raise ValidationError("Fill these on E-Invoice Settings: NRS Business ID.")

	verify.verify_auth = boom
	monkeypatch.setitem(__import__("sys").modules, "zinye_einvoice.core.verify_token", verify)
	assert onboarding.test_connection("Zinye Ltd - NRS") == {
		"passed": False, "message": "Fill these on E-Invoice Settings: NRS Business ID.",
	}


def test_finish_turns_on_submission_and_marks_the_setup_done(site, monkeypatch):
	row = _row(site)
	cleared = []
	monkeypatch.setattr(frappe, "defaults", types.SimpleNamespace(clear_default=cleared.append), raising=False)
	out = onboarding.finish("Zinye Ltd - NRS", 1)
	assert out == {"name": "Zinye Ltd - NRS", "use_for_submission": 1, "environment": "Sandbox"}
	assert row.use_for_submission == 1 and cleared == [onboarding.PENDING_DEFAULT]


def test_setup_wizard_slide_leaves_a_pending_flag_for_system_managers(monkeypatch):
	defaults = {}
	monkeypatch.setattr(frappe, "defaults", types.SimpleNamespace(
		set_global_default=defaults.__setitem__, get_global_default=defaults.get,
	), raising=False)
	monkeypatch.setattr(frappe, "get_roles", lambda: ["System Manager"], raising=False)

	onboarding.setup_wizard_complete({"einvoice_enable": 0})
	boot = _dict()
	onboarding.boot_session(boot)
	assert not boot.get("einvoice_setup_pending")

	onboarding.setup_wizard_complete({"einvoice_enable": "1"})
	onboarding.boot_session(boot)
	assert boot.einvoice_setup_pending == 1

	monkeypatch.setattr(frappe, "get_roles", lambda: ["Accounts User"], raising=False)
	boot = _dict()
	onboarding.boot_session(boot)
	assert not boot.get("einvoice_setup_pending")


def test_outbound_ip_from_site_config_wins():
	frappe.conf.einvoice_outbound_ip = "10.0.0.7"
	assert onboarding.get_outbound_ip() == "10.0.0.7"


def test_setup_files_are_wired_up():
	import json
	import pathlib

	from zinye_einvoice import hooks

	app = pathlib.Path(__file__).resolve().parents[2] / "zinye_einvoice"
	assert (app / "public" / hooks.setup_wizard_requires.split("zinye_einvoice/", 1)[1]).exists()
	assert all((app / "public" / p.split("zinye_einvoice/", 1)[1]).exists() for p in hooks.app_include_js)
	page = json.loads((app / "e_invoice/page/e_invoice_setup/e_invoice_setup.json").read_text())
	assert page["name"] == "e-invoice-setup"
	module = json.loads((app / "e_invoice/module_onboarding/e_invoice/e_invoice.json").read_text())
	for row in module["steps"]:
		folder = row["step"].lower().replace(" ", "_").replace("-", "_")
		step = json.loads((app / f"e_invoice/onboarding_step/{folder}/{folder}.json").read_text())
		assert step["name"] == row["step"]
	assert module["steps"][0]["step"] == onboarding.ONBOARDING_STEP
	workspace = json.loads((app / "e_invoice/workspace/e_invoice/e_invoice.json").read_text())
	assert {"onboarding_name": "E-Invoice", "col": 12} in [b["data"] for b in json.loads(workspace["content"])]
