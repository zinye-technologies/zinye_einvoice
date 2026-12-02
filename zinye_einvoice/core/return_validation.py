"""Credit notes that ERPNext's returned-items check would refuse.

Some e-invoicing credit notes reference an original invoice but do not mirror
its items (a price correction, or a return of more than ERPNext thinks is
left). Ticking "Skip Validation for Credit Note" on such a Sales Invoice skips
ERPNext's ``validate_returned_items`` for that one document.

ERPNext has no hook for this check: ``AccountsController.validate`` calls
``validate_return``, which calls the module-level ``validate_returned_items``.
Upstream replaced that function for the whole process the moment ``hooks.py``
was imported. Here instead:

- the wrapper is installed lazily, from this app's own ``before_validate`` on
  Sales Invoice, and only once per process;
- it skips the check only for a document this app has flagged in
  ``before_validate`` (a Sales Invoice return with ``return_against``, the
  box ticked, and e-invoicing enabled for its company). Every other document,
  including those of other sites served by the same worker, gets ERPNext's
  check unchanged;
- if ERPNext renames or moves the function, nothing is patched, the normal
  ERPNext check runs (the safe direction), and one Error Log says why.
"""

import frappe

FLAG = "zinye_skip_returned_items_check"
SKIP_FIELD = "custom_skip_validation_for_credit_note"
TARGET_MODULE = "erpnext.controllers.sales_and_purchase_return"
TARGET_FUNCTION = "validate_returned_items"
_MARK = "_zinye_einvoice_wrapper"


def before_validate(doc, method=None):
	"""Sales Invoice before_validate (hooks.py)."""
	skip = should_skip(doc)
	doc.flags[FLAG] = skip
	if skip:
		install()


def should_skip(doc):
	if doc.doctype != "Sales Invoice" or not doc.get("is_return") or not doc.get("return_against"):
		return False
	if not doc.get(SKIP_FIELD):
		return False
	from zinye_einvoice.core.provider_settings import is_einvoice_enabled

	return is_einvoice_enabled(doc.company)


def install():
	"""Wrap ERPNext's validate_returned_items once. Returns True when the
	wrapper is in place."""
	import importlib

	try:
		module = importlib.import_module(TARGET_MODULE)
		original = getattr(module, TARGET_FUNCTION)
	except (ImportError, AttributeError):
		_log_missing_target()
		return False

	if getattr(original, _MARK, False):
		return True

	def validate_returned_items(doc, *args, **kwargs):
		flags = getattr(doc, "flags", None) or {}
		if flags.get(FLAG):
			return None
		return original(doc, *args, **kwargs)

	setattr(validate_returned_items, _MARK, True)
	validate_returned_items.__wrapped__ = original
	validate_returned_items.__doc__ = original.__doc__
	setattr(module, TARGET_FUNCTION, validate_returned_items)
	return True


def _log_missing_target():
	cache_key = "zinye_einvoice_return_validation_missing"
	try:
		if frappe.cache().get_value(cache_key):
			return
		frappe.cache().set_value(cache_key, 1, expires_in_sec=24 * 60 * 60)
	except Exception:
		pass
	frappe.log_error(
		f"{TARGET_MODULE}.{TARGET_FUNCTION} was not found, so 'Skip Validation for Credit Note' "
		"has no effect and ERPNext's returned-items check runs for every credit note. "
		"Update zinye_einvoice/core/return_validation.py for this ERPNext version.",
		"E-Invoice: credit note skip unavailable",
	)
