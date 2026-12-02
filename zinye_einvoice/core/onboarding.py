"""Set Up E-Invoicing: the guided setup behind the e-invoice-setup page.

One pass over everything a tenant needs, in the order that works:
company and country, provider and environment, the provider's keys (the
NRS crypto_keys.txt can be pasted whole), the country's identity fields
(TIN in Nigeria, Peppol ID only where Peppol is used), an inline Test Auth,
the IP whitelisting note for providers that need it, and Use for Submission.

The page is re-runnable: for an existing company + provider it edits the
same E-Invoice Settings row, and leaves blank keys as they were. New sites
get here from the Frappe setup wizard slide (public/js/setup_wizard.js) and
everyone from the E-Invoice workspace onboarding.
"""

import frappe
from frappe import _

from zinye_einvoice.core.environments import (
	PRODUCTION,
	is_test_environment,
	sandbox_fieldname,
)

SETTINGS = "E-Invoice Settings"
PENDING_DEFAULT = "einvoice_setup_pending"
ONBOARDING_STEP = "E-Invoice Run Setup"

# Credential fields the page asks for, per Auth Type. A certificate file
# is attached on the form itself.
AUTH_FIELDS = {
	"api_key": (
		{"fieldname": "api_key", "label": "API Key", "fieldtype": "Password", "reqd": 1},
		{"fieldname": "api_secret", "label": "API Secret", "fieldtype": "Password"},
	),
	"oauth2": (
		{"fieldname": "client_id", "label": "Client ID", "fieldtype": "Data", "reqd": 1},
		{"fieldname": "client_secret", "label": "Client Secret", "fieldtype": "Password", "reqd": 1},
		{"fieldname": "scope", "label": "Scope", "fieldtype": "Data"},
	),
	"basic": (
		{"fieldname": "username", "label": "Username", "fieldtype": "Data", "reqd": 1},
		{"fieldname": "password", "label": "Password", "fieldtype": "Password", "reqd": 1},
	),
	"certificate": (
		{"fieldname": "private_key", "label": "Private Key", "fieldtype": "Password"},
		{"fieldname": "certificate_passphrase", "label": "Certificate Passphrase", "fieldtype": "Password"},
	),
}
OUTBOUND_IP_CACHE_KEY = "einvoice_outbound_ip"


def _only_system_manager():
	frappe.only_for("System Manager")


# ---------------------------------------------------------------- what the page shows
@frappe.whitelist()
def get_companies():
	"""Companies with the country each is in and whether that country is supported."""
	_only_system_manager()
	from zinye_einvoice.core.registry import _countries

	known = _countries()
	return [
		{"name": c.name, "country": c.country, "supported": c.country in known}
		for c in frappe.get_all("Company", fields=["name", "country"], order_by="name")
	]


@frappe.whitelist()
def get_context(company: str, provider: str | None = None, environment: str | None = None):
	"""Everything the page needs for one company: its country's labels and
	providers, the chosen provider's fields and defaults, and what the
	existing settings row already has (never the secrets themselves)."""
	_only_system_manager()
	from zinye_einvoice.core.registry import adapter_class_for, get_profile, providers_for_company

	profile = get_profile(company)
	labels = profile.ui_labels() or {}
	providers = providers_for_company(company)
	if not provider and len(providers) == 1:
		provider = providers[0]
	row = find_row(company, provider) if provider else None
	environment = environment or (row and row.get("custom_environment")) or "Sandbox"

	out = {
		"company": company,
		"country": profile.country_name,
		"labels": labels,
		"providers": providers,
		"provider": provider,
		"environment": environment,
		"tax_id": frappe.db.get_value("Company", company, "tax_id") or "",
		"row": None,
		"fields": [],
		"provider_fields": [],
	}
	if not provider:
		return out

	from zinye_einvoice.core.registry import assert_provider_registered, get_provider_defaults

	assert_provider_registered(provider, company=company)
	adapter_class = adapter_class_for(company, provider)

	defaults = get_provider_defaults(company, provider, environment)
	auth_type = defaults.get("auth_type") or (row and row.get("auth_type")) or "api_key"
	test = is_test_environment(environment)
	out.update(
		auth_type=auth_type,
		defaults=defaults,
		fields=list(AUTH_FIELDS.get(auth_type, ())),
		provider_fields=list(getattr(adapter_class, "SETUP_FIELDS", ()) or ()),
		setup_notes=getattr(adapter_class, "SETUP_NOTES", None),
		requires_ip_whitelist=bool(defaults.get("requires_ip_whitelist")),
	)
	if out["requires_ip_whitelist"]:
		out["server_ip"] = get_outbound_ip()

	suggested = defaults.get("sandbox_base_url") if test else defaults.get("production_base_url")
	if row:
		out["row"] = describe_row(row, environment, adapter_class)
		out["base_url"] = out["row"]["base_url"] or suggested or ""
	else:
		out["base_url"] = suggested or ""
	return out


def find_row(company, provider):
	"""The company's E-Invoice Settings row for this provider: the one used
	for submission first, then the most recently changed."""
	names = frappe.get_all(
		SETTINGS,
		filters={"company": company, "provider": provider},
		fields=["name", "use_for_submission", "enabled"],
		order_by="modified desc",
	)
	if not names:
		return None
	names.sort(key=lambda r: (not r.use_for_submission, not r.enabled))
	return frappe.get_doc(SETTINGS, names[0].name)


def describe_row(row, environment, adapter_class=None):
	"""What the page shows about an existing row: plain values and, for
	secrets, only whether one is stored for the chosen environment."""
	from zinye_einvoice.core.environments import environment_fields

	fields = environment_fields(adapter_class=adapter_class)
	test = is_test_environment(environment)

	def name_for(fieldname):
		return sandbox_fieldname(fieldname) if test and fieldname in fields else fieldname

	stored = {}
	for spec in [f for group in AUTH_FIELDS.values() for f in group] + list(
		getattr(adapter_class, "SETUP_FIELDS", ()) or ()
	):
		fieldname = spec["fieldname"]
		if spec.get("fieldtype") == "Password" or spec.get("secret"):
			stored[fieldname] = bool(row.get(name_for(fieldname)))
		else:
			stored[fieldname] = row.get(name_for(fieldname)) or ""
	return {
		"name": row.name,
		"environment": row.get("custom_environment"),
		"enabled": row.enabled,
		"use_for_submission": row.use_for_submission,
		"last_test_status": row.get("last_test_status"),
		"participant_id": row.get("participant_id") or "",
		"base_url": row.get(name_for("base_url")) or "",
		"stored": stored,
	}


# ---------------------------------------------------------------- server IP
def get_outbound_ip():
	"""The address this server calls providers from, for IP whitelisting.
	site_config ``einvoice_outbound_ip`` wins (behind NAT or a proxy);
	otherwise asked once a day from a public echo service. None if unknown."""
	configured = frappe.conf.get("einvoice_outbound_ip")
	if configured:
		return configured
	cached = frappe.cache().get_value(OUTBOUND_IP_CACHE_KEY)
	if cached:
		return cached
	try:
		import requests

		ip = requests.get("https://api.ipify.org", timeout=5).text.strip()
	except Exception:
		return None
	if not ip or len(ip) > 45:
		return None
	frappe.cache().set_value(OUTBOUND_IP_CACHE_KEY, ip, expires_in_sec=24 * 3600)
	return ip


# ---------------------------------------------------------------- saving
@frappe.whitelist(methods=["POST"])
def save(
	company: str,
	provider: str,
	environment: str,
	values: str | dict | None = None,
	tax_id: str | None = None,
	participant_id: str | None = None,
):
	"""Create or update the company's row for this provider with the keys for
	``environment``. Blank values keep what the row already has. Returns the
	row's name; the row is enabled but not yet used for submission."""
	_only_system_manager()
	from zinye_einvoice.core.environments import environment_fields
	from zinye_einvoice.core.registry import adapter_class_for, assert_provider_registered

	if environment not in ("Sandbox", "Pre-Production", PRODUCTION):
		frappe.throw(_("Pick Sandbox, Pre-Production or Production."))
	assert_provider_registered(provider, company=company)
	values = frappe.parse_json(values) if values else {}
	adapter_class = adapter_class_for(company, provider)
	per_environment = environment_fields(adapter_class=adapter_class)
	test = is_test_environment(environment)

	row = find_row(company, provider)
	if row is None:
		row = frappe.new_doc(SETTINGS)
		row.company = company
		row.provider = provider
		row.provider_name = _new_row_name(company, provider)

	row.custom_environment = environment
	row.enabled = 1

	allowed = {f["fieldname"] for group in AUTH_FIELDS.values() for f in group}
	allowed |= {f["fieldname"] for f in getattr(adapter_class, "SETUP_FIELDS", ()) or ()}
	allowed |= {"base_url"}
	for fieldname, value in (values or {}).items():
		if fieldname not in allowed:
			continue
		value = (value or "").strip() if isinstance(value, str) else value
		if not value:
			continue  # blank: keep what is stored
		target = sandbox_fieldname(fieldname) if test and fieldname in per_environment else fieldname
		setattr(row, target, value)

	if participant_id is not None:
		row.participant_id = participant_id.strip()

	tax_id = (tax_id or "").strip()
	if tax_id:
		row.trn = tax_id
		if frappe.db.get_value("Company", company, "tax_id") != tax_id:
			frappe.db.set_value("Company", company, "tax_id", tax_id)

	row.save()
	return row.name


def _new_row_name(company, provider):
	base = f"{company} - {provider}"
	name, n = base, 1
	while frappe.db.exists(SETTINGS, name):
		n += 1
		name = f"{base} {n}"
	return name


@frappe.whitelist(methods=["POST"])
def test_connection(settings_name: str):
	"""Test Auth for the row, as the form's Verify Token button does, with
	one answer shape for every provider: {"passed": bool, "message": str}."""
	_only_system_manager()
	from zinye_einvoice.core.verify_token import verify_auth

	frappe.db.set_value(SETTINGS, settings_name, "last_test_status", "Never", update_modified=False)
	try:
		result = verify_auth(provider_settings=settings_name)
	except Exception as e:
		frappe.clear_last_message()
		return {"passed": False, "message": str(e)}
	return {"passed": test_passed(result, frappe.db.get_value(SETTINGS, settings_name, "last_test_status")),
	        "message": result_message(result)}


def test_passed(result, last_test_status):
	"""Adapters answer Test Auth in different shapes; most record Passed or
	Failed on the row, the rest say so in the result."""
	if last_test_status in ("Passed", "Failed"):
		return last_test_status == "Passed"
	if isinstance(result, dict):
		if "ok" in result:
			return bool(result["ok"])
		if result.get("status") in ("success", "Passed"):
			return True
		status = result.get("http_status") or result.get("status_code")
		if isinstance(status, int):
			return 200 <= status < 300
	return False


def result_message(result):
	if isinstance(result, dict):
		message = result.get("message") or result.get("error")
		if message:
			return str(message)[:500]
	return ""


@frappe.whitelist(methods=["POST"])
def finish(settings_name: str, use_for_submission: int | str = 1):
	"""Last step: tick Use for Submission (unticks the company's other rows)
	and mark the setup done."""
	_only_system_manager()
	row = frappe.get_doc(SETTINGS, settings_name)
	row.enabled = 1
	row.use_for_submission = 1 if frappe.utils.cint(use_for_submission) else 0
	row.save()
	mark_setup_done()
	return {
		"name": row.name,
		"use_for_submission": row.use_for_submission,
		"environment": row.get("custom_environment"),
	}


def mark_setup_done():
	frappe.defaults.clear_default(PENDING_DEFAULT)
	if frappe.db.exists("Onboarding Step", ONBOARDING_STEP):
		frappe.db.set_value("Onboarding Step", ONBOARDING_STEP, "is_complete", 1)


# ---------------------------------------------------------------- Frappe setup wizard
def setup_wizard_complete(wizard_values=None):
	"""hooks.setup_wizard_complete (called with the wizard's values): the new
	site ticked "Set up e-invoicing" on our slide; send the first System
	Manager to the setup page."""
	wizard_values = wizard_values or {}
	if frappe.utils.cint(wizard_values.get("einvoice_enable")):
		frappe.defaults.set_global_default(PENDING_DEFAULT, 1)


def boot_session(bootinfo):
	"""hooks.boot_session: tell the desk to offer the setup page."""
	if "System Manager" in frappe.get_roles() and frappe.defaults.get_global_default(PENDING_DEFAULT):
		bootinfo.einvoice_setup_pending = 1
