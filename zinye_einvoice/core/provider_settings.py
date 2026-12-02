"""Shared helper for reading E-Invoice Settings."""

import json
import re

import frappe
from frappe import _

# Keys blanked out before a provider response is saved on E-Invoice Settings,
# so the diagnostics fields never turn into "store secrets in the database".
_SENSITIVE_KEYS = {
	"secret", "webhook_secret", "client_secret", "api_secret",
	"access_token", "refresh_token", "id_token", "token", "jwt",
	"api_key", "apikey", "password", "private_key", "authorization",
	"certificate_passphrase",
}


_URL_KEY = re.compile(r"([?&]key=)[^&\s\"']+")


def get_submission_settings_name(company):
	"""Name of the company's E-Invoice Settings row used for submission, or None."""
	if not company:
		return None
	return frappe.db.get_value(
		"E-Invoice Settings",
		{"company": company, "enabled": 1, "use_for_submission": 1},
		"name",
	)


def is_einvoice_enabled(company):
	"""E-invoicing is on for a company when one of its E-Invoice Settings rows
	is enabled and ticked Use for Submission."""
	return bool(get_submission_settings_name(company))


def get_active_provider_settings(company):
	"""Return the E-Invoice Settings row the company submits through."""
	name = get_submission_settings_name(company)
	if not name:
		frappe.throw(
			_(
				"E-invoicing is not set up for {0}. Open E-Invoice Settings, enable a row "
				"for this company and tick Use for Submission."
			).format(company),
			title=_("E-Invoice Settings missing"),
		)
	return frappe.get_doc("E-Invoice Settings", name)


def get_settings_for_action(company=None, provider_settings=None):
	"""Resolve which E-Invoice Settings row a button"""
	if provider_settings:
		return frappe.get_doc("E-Invoice Settings", provider_settings)
	return get_active_provider_settings(company)


def get_base_url(settings):
	"""Base URL in use for the row's Environment; an override wins only if
	someone deliberately set it."""
	from zinye_einvoice.core.environments import effective_base_url

	return effective_base_url(settings)


def _redact(value):
	"""Recursively blank out anything that looks like a secret."""
	if isinstance(value, dict):
		return {
			k: ("***redacted***" if k.lower() in _SENSITIVE_KEYS else _redact(v))
			for k, v in value.items()
		}
	if isinstance(value, list):
		return [_redact(v) for v in value]
	if isinstance(value, str):
		# listener URLs carry the row's webhook key (core/webhook_auth.py)
		return _URL_KEY.sub(r"\1***redacted***", value)
	return value


def save_last_response(settings, fieldname, data):
	"""Save a redacted, pretty-printed copy of an API response """
	if data is None:
		return
	try:
		redacted = _redact(data)
		text = redacted if isinstance(redacted, str) else json.dumps(redacted, indent=2)
		settings.db_set(fieldname, text)
	except Exception:
		frappe.log_error(frappe.get_traceback(), "E-Invoice Response Log Error")

@frappe.whitelist()
def allows_credit_note_without_original(company: str) -> bool:
	"""Used by the Sales Invoice form to show the 'Return Against' fallback field."""
	name = get_submission_settings_name(company)
	return bool(name and frappe.db.get_value("E-Invoice Settings", name, "allow_credit_note_without_original"))
