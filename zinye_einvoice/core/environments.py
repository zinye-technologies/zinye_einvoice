"""Sandbox and production credentials on one E-Invoice Settings row.

Each row holds two sets of connection details: the production set in the
original fields (Base URL, API Key, Client Secret, ...) and the test set in
``sandbox_*`` fields. The row's Environment decides which set is used:
Sandbox and Pre-Production read the test set, Production reads the
production set. A test environment never falls back to the production
fields, so switching a row to Sandbox can never send a real fiscal invoice.

Adapters do not need to know about this. ``registry.get_adapter`` hands them
``settings_for_environment(row)``, a view of the row on which
``settings.api_key``, ``settings.get("base_url")`` and
``settings.get_password("api_secret")`` return the active environment's
value. Everything else (name, company, db_set, save, ...) passes through.

A country adds its own per-environment fields with ``ENVIRONMENT_FIELDS`` on
its adapter (NRS: the crypto keys); their test copies are Custom Fields named
by ``sandbox_fieldname()``.
"""

import frappe
from frappe import _

PRODUCTION = "Production"
TEST_ENVIRONMENTS = ("Sandbox", "Pre-Production")

# Connection fields of the E-Invoice Settings DocType that differ per environment.
ENVIRONMENT_FIELDS = (
	"base_url",
	"base_url_override",
	"client_id",
	"client_secret",
	"scope",
	"api_key",
	"api_secret",
	"username",
	"password",
	"certificate",
	"private_key",
	"certificate_passphrase",
)


def sandbox_fieldname(fieldname):
	"""Name of the test copy of a field: base_url -> sandbox_base_url,
	custom_nrs_public_key -> custom_sandbox_nrs_public_key."""
	if fieldname.startswith("custom_"):
		return "custom_sandbox_" + fieldname[len("custom_") :]
	return "sandbox_" + fieldname


def is_test_environment(environment):
	"""Anything that is not exactly Production counts as a test environment,
	so an empty or unknown value never reaches the production keys."""
	return (environment or "").strip() != PRODUCTION


def environment_fields(settings=None, adapter_class=None):
	"""The fields that differ per environment for this row's provider."""
	if adapter_class is None and settings is not None:
		adapter_class = _adapter_class(settings)
	extra = tuple(getattr(adapter_class, "ENVIRONMENT_FIELDS", ()) or ())
	return ENVIRONMENT_FIELDS + extra


def _adapter_class(settings):
	from zinye_einvoice.core.registry import adapter_class_for

	try:
		return adapter_class_for(settings.get("company"), settings.get("provider"))
	except Exception:
		frappe.clear_last_message()
		return None


def active_fieldname(settings, fieldname, fields=None):
	"""The field that holds ``fieldname`` for the row's current Environment."""
	fields = fields if fields is not None else environment_fields(settings)
	if fieldname in fields and is_test_environment(settings.get("custom_environment")):
		return sandbox_fieldname(fieldname)
	return fieldname


def effective_base_url(row):
	"""Base URL in use for a row (a doc or a get_all dict with base_url,
	base_url_override, the sandbox_ pair and custom_environment)."""
	if is_test_environment(row.get("custom_environment")):
		url = row.get("sandbox_base_url_override") or row.get("sandbox_base_url")
	else:
		url = row.get("base_url_override") or row.get("base_url")
	return (url or "").rstrip("/")


class EnvironmentSettings:
	"""A view of an E-Invoice Settings doc that reads (and writes) the
	connection fields of its current Environment."""

	def __init__(self, doc, fields=None):
		object.__setattr__(self, "_doc", doc)
		object.__setattr__(self, "_fields", tuple(fields if fields is not None else environment_fields(doc)))

	# the underlying row, for code that needs it
	@property
	def doc(self):
		return self._doc

	@property
	def is_test(self):
		return is_test_environment(self._doc.get("custom_environment"))

	def _map(self, fieldname):
		if self.is_test and fieldname in self._fields:
			return sandbox_fieldname(fieldname)
		return fieldname

	def __getattr__(self, key):
		if key.startswith("__"):
			raise AttributeError(key)
		return getattr(self._doc, self._map(key))

	def __setattr__(self, key, value):
		setattr(self._doc, self._map(key), value)

	def get(self, key, default=None, *args, **kwargs):
		if isinstance(key, str):
			key = self._map(key)
		return self._doc.get(key, default, *args, **kwargs)

	def set(self, key, value, *args, **kwargs):
		return self._doc.set(self._map(key), value, *args, **kwargs)

	def get_password(self, fieldname="password", raise_exception=True):
		return self._doc.get_password(self._map(fieldname), raise_exception=raise_exception)

	def db_set(self, fieldname, value=None, *args, **kwargs):
		if isinstance(fieldname, dict):
			fieldname = {self._map(k): v for k, v in fieldname.items()}
			return self._doc.db_set(fieldname, value, *args, **kwargs)
		return self._doc.db_set(self._map(fieldname), value, *args, **kwargs)


def settings_for_environment(settings, adapter_class=None):
	"""Wrap an E-Invoice Settings doc so its connection fields follow the
	Environment. Safe to call on an already wrapped doc."""
	if isinstance(settings, EnvironmentSettings):
		return settings
	return EnvironmentSettings(settings, environment_fields(settings, adapter_class))


# ---------------------------------------------------------------- safety checks
def known_urls(adapter_class, test):
	"""Base URLs the adapter declares for test environments or for Production."""
	urls = getattr(adapter_class, "BASE_URLS", None) or {}
	return {
		(url or "").rstrip("/")
		for env, url in urls.items()
		if url and is_test_environment(env) == test
	}


def check_environment_urls(settings, adapter_class=None):
	"""Refuse a Base URL that belongs to the other environment: a production
	address on a test environment would send real fiscal invoices, and a
	sandbox address on Production would quietly never report anything."""
	adapter_class = adapter_class if adapter_class is not None else _adapter_class(settings)
	if adapter_class is None:
		return
	test = is_test_environment(settings.get("custom_environment"))
	url = effective_base_url(settings)
	if not url:
		return
	if test and url in known_urls(adapter_class, test=False):
		frappe.throw(
			_(
				"The Sandbox Base URL {0} is {1}'s production address. Enter the sandbox address, "
				"so test invoices are never reported for real."
			).format(url, settings.get("provider")),
			title=_("Production address on a test environment"),
		)
	if not test and url in known_urls(adapter_class, test=True):
		frappe.throw(
			_(
				"Environment is Production but the Production Base URL {0} is {1}'s sandbox address. "
				"Enter the production address from your provider, or set Environment back to Sandbox."
			).format(url, settings.get("provider")),
			title=_("Sandbox address on Production"),
		)


def same_credentials(settings, fields=None):
	"""Password fields whose production and sandbox values are identical
	(likely the sandbox keys left in the production fields)."""
	fields = fields if fields is not None else environment_fields(settings)
	same = []
	for fieldname in ("api_key", "api_secret", "client_secret", "password", "private_key"):
		if fieldname not in fields:
			continue
		prod = settings.get_password(fieldname, raise_exception=False)
		test = settings.get_password(sandbox_fieldname(fieldname), raise_exception=False)
		if prod and prod == test:
			same.append(fieldname)
	return same


# ---------------------------------------------------------------- existing rows
def split_existing_rows():
	"""Rows saved before the sandbox fields existed kept their test keys in
	the main fields. For each such row on a test environment, copy them into
	the sandbox fields so the row keeps working exactly as before. The main
	fields are left as they are; Production refuses a sandbox Base URL (see
	check_environment_urls), so nothing is sent for real until production
	keys are entered. Runs once per row (``environments_split``)."""
	from frappe.utils.password import get_decrypted_password, set_encrypted_password

	doctype = "E-Invoice Settings"
	# on a fresh install after_install runs before the fixtures add Environment
	if not all(frappe.db.has_column(doctype, c) for c in ("environments_split", "custom_environment")):
		return []
	meta = frappe.get_meta(doctype)

	done = []
	for row in frappe.get_all(doctype, filters={"environments_split": 0}, fields=["name", "company", "provider", "custom_environment"]):
		if is_test_environment(row.custom_environment):
			for fieldname in environment_fields(row):
				target = sandbox_fieldname(fieldname)
				source_df, target_df = meta.get_field(fieldname), meta.get_field(target)
				if not (source_df and target_df):
					continue
				if source_df.fieldtype == "Password":
					value = get_decrypted_password(doctype, row.name, fieldname, raise_exception=False)
					if value and not get_decrypted_password(doctype, row.name, target, raise_exception=False):
						set_encrypted_password(doctype, row.name, value, target)
						frappe.db.set_value(doctype, row.name, target, "*" * len(value), update_modified=False)
				else:
					value = frappe.db.get_value(doctype, row.name, fieldname)
					if value and not frappe.db.get_value(doctype, row.name, target):
						frappe.db.set_value(doctype, row.name, target, value, update_modified=False)
		frappe.db.set_value(doctype, row.name, "environments_split", 1, update_modified=False)
		done.append(row.name)
	return done
