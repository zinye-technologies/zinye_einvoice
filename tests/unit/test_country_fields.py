"""A tenant in one country should not get another country's fields, address
rules or provider jobs."""

import json
import pathlib
import sys
import types

import frappe
import pytest

from tests.fake_frappe import ValidationError, store
from zinye_einvoice.core import scheduler, setup, validation
from zinye_einvoice.countries.ae.profile import AeProfile
from zinye_einvoice.countries.be.profile import BeProfile
from zinye_einvoice.countries.om.profile import OmProfile

ROOT = pathlib.Path(__file__).resolve().parents[2] / "zinye_einvoice"
SHARED = ROOT / "fixtures/custom_field.json"
COUNTRY = {cc: ROOT / f"countries/{cc}/fixtures/custom_field.json" for cc in ("ae", "om", "be")}

# fields that only one country's code reads
COUNTRY_ONLY = {
	"ae": {"emirate", "custom_fz_beneficiary_id", "custom_rcm_nature_code",
	       "custom_marmin_profile_id", "custom_submit_to_authority"},
	"om": {"custom_governorate", "custom_om_special_zone", "custom_om_transaction_type_code",
	       "custom_om_credit_note_reason_code", "custom_om_vat_exemption_reason_code",
	       "custom_om_zero_rating_reason_code", "custom_is_b2c_customer"},
}


def _load(path):
	return json.loads(path.read_text())


# ---------------------------------------------------------------- fixtures
def test_shared_fixture_has_no_country_only_field():
	shared = {f["fieldname"] for f in _load(SHARED)}
	for cc, names in COUNTRY_ONLY.items():
		assert not shared & names, f"{cc} fields in the shared fixture: {shared & names}"
	assert not [n for n in shared if "_om_" in n or "emirate" in n or "governorate" in n]


def test_country_only_fields_live_in_their_country_fixture():
	for cc, names in COUNTRY_ONLY.items():
		present = {f["fieldname"] for f in _load(COUNTRY[cc])}
		assert names <= present, f"missing from {cc}: {names - present}"


def test_shared_fields_are_not_anchored_on_country_fields():
	"""A shared field placed after a field the site may not have would land
	at the end of the form."""
	shared = _load(SHARED)
	shared_keys = {(f["dt"], f["fieldname"]) for f in shared}
	country_keys = set()
	for path in COUNTRY.values():
		country_keys |= {(f["dt"], f["fieldname"]) for f in _load(path)}
	for f in shared:
		anchor = (f["dt"], f.get("insert_after"))
		assert anchor in shared_keys or anchor not in country_keys, f"{f['dt']}.{f['fieldname']} after {anchor[1]}"


def test_shared_fixture_has_no_insert_after_cycle():
	shared = _load(SHARED)
	for dt in {f["dt"] for f in shared}:
		after = {f["fieldname"]: f["insert_after"] for f in shared if f["dt"] == dt}
		for start in after:
			seen, field = set(), start
			while field in after:
				assert field not in seen, f"cycle in {dt} at {start}"
				seen.add(field)
				field = after[field]


@pytest.fixture
def custom_fields(monkeypatch):
	"""Custom Field rows on a fake site, and the calls setup.py makes."""
	created = []
	module = types.ModuleType("frappe.custom.doctype.custom_field.custom_field")
	module.create_custom_fields = lambda fields, update=False: created.append(fields)
	for name in ("frappe.custom", "frappe.custom.doctype", "frappe.custom.doctype.custom_field"):
		monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
	monkeypatch.setitem(sys.modules, module.__name__, module)
	monkeypatch.setattr(frappe, "get_file_json", lambda path: json.loads(pathlib.Path(path).read_text()), raising=False)
	monkeypatch.setattr(frappe, "get_module", lambda name: sys.modules[name], raising=False)
	monkeypatch.setattr(frappe, "clear_cache", lambda **k: None, raising=False)
	deleted = []
	monkeypatch.setattr(frappe, "delete_doc", lambda dt, name, **k: deleted.append(name), raising=False)
	countries = {
		"United Arab Emirates": "zinye_einvoice.countries.ae.profile.AeProfile",
		"Oman": "zinye_einvoice.countries.om.profile.OmProfile",
		"Belgium": "zinye_einvoice.countries.be.profile.BeProfile",
	}
	monkeypatch.setattr(setup, "_countries", lambda: countries)
	monkeypatch.setattr(
		setup, "get_profile_for_country",
		lambda c: {"United Arab Emirates": AeProfile, "Oman": OmProfile, "Belgium": BeProfile}[c](),
	)
	for f in _load(COUNTRY["ae"]) + _load(COUNTRY["om"]):
		store.add("Custom Field", f"{f['dt']}-{f['fieldname']}", dt=f["dt"], fieldname=f["fieldname"],
		          module="E-Invoice")
	return created, deleted


def test_country_fields_are_installed_without_the_shared_module(custom_fields):
	created, _deleted = custom_fields
	setup.sync_country_fields(["Belgium"])
	(fields,) = created
	assert all("module" not in entry for entries in fields.values() for entry in entries)


def test_leftover_fields_of_unused_countries_are_removed(custom_fields):
	_created, deleted = custom_fields
	store.add("Company", "Brussels BV", country="Belgium")
	store.add("Company", "Dubai LLC", country="United Arab Emirates")

	setup.remove_unused_country_fields()

	assert "Address-custom_governorate" in deleted  # Oman not used here
	assert "Sales Invoice-custom_om_credit_note_reason_code" in deleted
	assert "Address-emirate" not in deleted  # UAE is used
	assert store.docs[("Custom Field", "Address-emirate")]["module"] is None
	# a field also in the shared fixture is never removed
	assert "Sales Invoice-custom_vat_category" not in deleted


# ---------------------------------------------------------------- address rules
def _address(**fields):
	base = dict(name="ADDR-1", address_line1="1 Street", city="City", country="United Arab Emirates",
	            pincode="00000", email_id="a@b.c", phone="1")
	base.update(fields)
	return frappe._dict(base)


def test_uae_requires_emirate_email_and_phone():
	missing = AeProfile().missing_address_fields(_address(emirate=None, email_id="", phone=None))
	assert missing == ["Email Address", "Phone", "Emirate"]
	assert AeProfile().missing_address_fields(_address(emirate="Dubai")) == []


def test_uae_does_not_ask_a_foreign_address_for_an_emirate():
	assert AeProfile().missing_address_fields(_address(country="India")) == []


def test_belgium_needs_no_email_phone_or_region():
	addr = _address(country="Belgium", email_id=None, phone=None)
	assert BeProfile().missing_address_fields(addr) == []
	assert BeProfile().missing_address_fields(_address(country="Belgium", pincode="")) == ["Postal Code"]


def test_oman_governorate_is_optional():
	assert OmProfile().missing_address_fields(_address(country="Oman")) == []


def test_invoice_check_uses_the_company_country_rules():
	store.add("Customer", "Brussels Buyer", customer_primary_address="ADDR-BE")
	store.add("Address", "ADDR-BE", address_line1="Rue 1", city="Brussels", country="Belgium", pincode="1000")
	doc = frappe._dict(doctype="Sales Invoice", customer="Brussels Buyer", company="Brussels BV")
	validation.validate_party_address(doc, BeProfile())  # no email or phone: fine in Belgium

	with pytest.raises(ValidationError):
		validation.validate_party_address(doc, AeProfile())  # UAE rules would refuse it


# ---------------------------------------------------------------- provider jobs
@pytest.fixture
def jobs(monkeypatch):
	ran = []
	hooks = {"einvoice_scheduled_jobs": {"hourly": {
		"KGRN Chartered Accountants": ["jobs.kgrn_pull"],
		"Broken Provider": ["jobs.broken"],
	}}}
	monkeypatch.setattr(frappe, "get_hooks", lambda name=None: hooks.get(name), raising=False)

	def get_attr(path):
		if path == "jobs.broken":
			def broken():
				raise RuntimeError("down")
			return broken
		return lambda: ran.append(path)

	monkeypatch.setattr(frappe, "get_attr", get_attr, raising=False)
	return ran


def test_provider_job_skipped_on_sites_without_that_provider(jobs):
	store.add("E-Invoice Settings", "BE", provider="A-Cube", enabled=1)
	store.add("E-Invoice Settings", "OLD", provider="KGRN Chartered Accountants", enabled=0)
	assert scheduler.run_hourly() == []
	assert jobs == []


def test_provider_job_runs_where_the_provider_is_enabled(jobs):
	store.add("E-Invoice Settings", "KG", provider="KGRN Chartered Accountants", enabled=1)
	store.add("E-Invoice Settings", "BR", provider="Broken Provider", enabled=1)
	assert scheduler.run_hourly() == ["jobs.kgrn_pull"]
	assert jobs == ["jobs.kgrn_pull"]
	assert frappe.calls.errors[-1][0] == "E-Invoice scheduled job failed - Broken Provider"


def test_hooks_no_longer_schedule_kgrn_for_everyone():
	import zinye_einvoice.hooks as hooks

	scheduled = [p for paths in hooks.scheduler_events["cron"].values() for p in paths]
	assert not [p for p in scheduled if ".countries." in p]
	assert "KGRN Chartered Accountants" in hooks.einvoice_scheduled_jobs["hourly"]


# ---------------------------------------------------------------- company made after install
class _Company(dict):
	def __init__(self, country, new=False, changed=False):
		super().__init__(country=country)
		self.country = country
		self.flags = types.SimpleNamespace(in_insert=new)
		self._changed = changed

	def has_value_changed(self, fieldname):
		return self._changed


@pytest.mark.parametrize(
	"company, synced",
	[
		(_Company("Nigeria", new=True), True),  # setup wizard after install
		(_Company("Nigeria", changed=True), True),  # country switched to Nigeria
		(_Company("Nigeria"), False),  # ordinary save: nothing to do
		(_Company("Atlantis", new=True), False),  # no profile for that country
	],
)
def test_country_fields_follow_a_new_company(monkeypatch, company, synced):
	calls = []
	monkeypatch.setattr(setup, "_countries", lambda: {"Nigeria": "x"})
	monkeypatch.setattr(setup, "countries_in_use", lambda: ["Nigeria"])
	monkeypatch.setattr(setup, "sync_country_fields", lambda countries=None: calls.append(countries))
	setup.company_on_update(company)
	assert calls == ([["Nigeria"]] if synced else [])
