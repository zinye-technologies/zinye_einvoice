"""Controller for E-Invoice Settings.

One doctype holds a company's whole e-invoicing setup. A row keeps both the
production and the sandbox connection details; its Environment picks which
set is used (core/environments.py). A company can have several rows; the
row with Use for Submission ticked decides whether e-invoicing is on for
the company and which provider sends its invoices.
"""

import frappe
from frappe import _
from frappe.model.document import Document


class EInvoiceSettings(Document):
	def validate(self):
		self.check_provider_registered()
		self.apply_provider_defaults()
		self.check_duplicate()
		self.mark_environments_split()
		self.check_auth_fields()
		self.check_environment_safety()
		self.enforce_single_enabled_environment()
		self.enforce_single_submission_row()
		self.ensure_webhook_listener_key()
		self.set_webhook_url()
		self.check_certificate_private()

	def on_update(self):
		"""Credentials or URL may have changed: drop this row's cached token
		so the next call fetches one with the new settings."""
		from zinye_einvoice.core.base import clear_cached_token

		clear_cached_token(self.name)

	def enforce_single_submission_row(self):
		"""Exactly one row per company is used to send invoices. Ticking Use for
		Submission here unticks it on the company's other rows."""
		if not self.enabled:
			self.use_for_submission = 0
		if not self.use_for_submission:
			return

		others = frappe.get_all(
			"E-Invoice Settings",
			filters={"company": self.company, "use_for_submission": 1, "name": ["!=", self.name or ""]},
			pluck="name",
		)
		for name in others:
			frappe.db.set_value("E-Invoice Settings", name, "use_for_submission", 0)

		if others:
			frappe.msgprint(
				_("{0} is no longer used for submission; invoices of {1} now go through {2}.").format(
					", ".join(others), self.company, self.name or self.provider
				),
				alert=True,
			)

	def check_certificate_private(self):
		"""A certificate attached as a public file can be downloaded by anyone."""
		if not self.certificate:
			return
		is_private = frappe.db.get_value("File", {"file_url": self.certificate}, "is_private")
		if not is_private:
			frappe.throw(
				_("The certificate must be attached as a private file. Remove it and attach it again with 'Is Private' ticked.")
			)
	def apply_provider_defaults(self):
		"""The provider decides the Auth Type; an empty Base URL takes the
		provider's address for this Environment when the adapter knows it."""
		from zinye_einvoice.core.registry import get_provider_defaults

		defaults = get_provider_defaults(self.company, self.provider, self.get("custom_environment"))
		if defaults.get("auth_type"):
			self.auth_type = defaults["auth_type"]
		if defaults.get("production_base_url") and not self.base_url:
			self.base_url = defaults["production_base_url"]
		if defaults.get("sandbox_base_url") and not self.get("sandbox_base_url"):
			self.sandbox_base_url = defaults["sandbox_base_url"]

		from zinye_einvoice.core.registry import adapter_class_for

		try:
			adapter_class = adapter_class_for(self.company, self.provider)
		except Exception:
			adapter_class = None
		if adapter_class:
			adapter_class.prepare_settings(self)

	def mark_environments_split(self):
		"""New rows keep their test keys in the sandbox fields from the start;
		older rows are moved over once by core/environments.split_existing_rows."""
		if self.is_new():
			self.environments_split = 1

	def check_auth_fields(self):
		"""The keys of the Environment the row is set to must be filled in."""
		from zinye_einvoice.core.environments import is_test_environment, settings_for_environment

		active = settings_for_environment(self)
		where = _("Sandbox") if is_test_environment(self.get("custom_environment")) else _("Production")
		if self.auth_type == "api_key" and not active.get_password("api_key", raise_exception=False):
			frappe.throw(_("Please enter the {0} API Key for Auth Type api_key.").format(where))
		if self.auth_type == "oauth2" and not (
			active.client_id and active.get_password("client_secret", raise_exception=False)
		):
			frappe.throw(_("Please enter the {0} Client ID and Client Secret for Auth Type oauth2.").format(where))

	def check_environment_safety(self):
		"""Test environments never point at a production address, and
		Production warns when it still carries the sandbox keys."""
		from zinye_einvoice.core.environments import (
			check_environment_urls,
			is_test_environment,
			same_credentials,
		)

		check_environment_urls(self)
		if is_test_environment(self.get("custom_environment")):
			return
		same = same_credentials(self)
		if same:
			frappe.msgprint(
				_(
					"Environment is Production but these production fields hold the same value as the sandbox ones: {0}. "
					"Enter the production keys from your provider's live account."
				).format(", ".join(same)),
				title=_("Sandbox keys on Production?"),
				indicator="orange",
			)

	def check_provider_registered(self):
		"""A row can only be saved for a provider that has an adapter in
		hooks.py; otherwise every submit would fail later with a traceback."""
		if not self.provider:
			return
		from zinye_einvoice.core.registry import assert_provider_registered

		assert_provider_registered(self.provider, company=self.company)

	def check_duplicate(self):
		"""One row per company + provider + environment."""
		if not self.provider:
			return

		existing = frappe.db.exists(
			"E-Invoice Settings",
			{
				"company": self.company,
				"provider": self.provider,
				"custom_environment": self.custom_environment,
				"name": ["!=", self.name or ""],
			},
		)
		if existing:
			frappe.throw(
				_(
					"An E-Invoice Settings row already exists for {0} + {1} + {2} ({3})."
				).format(self.company, self.provider, self.custom_environment, existing)
			)

	def enforce_single_enabled_environment(self):
		"""Only one environment per company + provider can be enabled, so
		get_active_provider_settings always finds exactly one row."""
		if not self.enabled:
			return

		others = frappe.get_all(
			"E-Invoice Settings",
			filters={
				"company": self.company,
				"provider": self.provider,
				"enabled": 1,
				"name": ["!=", self.name or ""],
			},
			pluck="name",
		)
		for name in others:
			frappe.db.set_value("E-Invoice Settings", name, "enabled", 0)

		if others:
			frappe.msgprint(
				_("Disabled {0} so only {1} is active for {2}.").format(
					", ".join(others), self.custom_environment, self.provider
				),
				alert=True,
			)

	def ensure_webhook_listener_key(self):
		"""Each row gets its own random key for the listener URL (see
		core/webhook_auth.py). Kept across saves; blank it to rotate."""
		if not self.webhook_listener_key:
			from zinye_einvoice.core.webhook_auth import new_listener_key

			self.webhook_listener_key = new_listener_key()

	def set_webhook_url(self):
		"""Fills Webhook URL with whichever provider this row actually is'
		own listener endpoint - asks that adapter for it (get_webhook_
		listener_url(), providers/base.py) rather than hardcoding Flick's
		URL here unconditionally, which is what this used to do even for a
		Marmin row. An ASP with no webhook API at all (Marmin today, base
		class default) just leaves this field blank instead of showing a
		URL for a listener that doesn't exist for it."""
		from zinye_einvoice.core.registry import get_adapter

		try:
			url = get_adapter(self).get_webhook_listener_url()
		except Exception:
			url = None
		self.webhook_url = url or ""

