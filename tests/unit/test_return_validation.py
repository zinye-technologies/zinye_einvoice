"""The credit-note skip replaces a process-wide ERPNext monkey-patch: it now
installs lazily and only skips ERPNext's check for documents this app flags."""

import sys
import types

import frappe
import pytest

from zinye_einvoice.core import provider_settings, return_validation

MODULE = "erpnext.controllers.sales_and_purchase_return"


class ReturnedItemsError(Exception):
	pass


@pytest.fixture
def erpnext(monkeypatch):
	"""A stand-in for ERPNext's module whose check always refuses."""
	calls = []

	def validate_returned_items(doc):
		calls.append(doc.name)
		raise ReturnedItemsError(doc.name)

	module = types.ModuleType(MODULE)
	module.validate_returned_items = validate_returned_items
	for name in ("erpnext", "erpnext.controllers"):
		monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
	monkeypatch.setitem(sys.modules, MODULE, module)
	monkeypatch.setattr(provider_settings, "is_einvoice_enabled", lambda company: company == "Acme")
	module.calls = calls
	return module


def _invoice(name="SINV-RET-1", doctype="Sales Invoice", company="Acme", skip=1, return_against="SINV-1"):
	return frappe._dict(
		doctype=doctype, name=name, company=company, is_return=1,
		return_against=return_against, custom_skip_validation_for_credit_note=skip,
		flags=frappe._dict(),
	)


def _erpnext_validate(doc):
	"""What ERPNext's validate_return does: look the function up on the module."""
	return sys.modules[MODULE].validate_returned_items(doc)


def test_importing_the_app_patches_nothing(erpnext):
	import importlib

	import zinye_einvoice.hooks as hooks

	importlib.reload(hooks)
	assert not getattr(erpnext.validate_returned_items, return_validation._MARK, False)


def test_flagged_credit_note_skips_the_check(erpnext):
	doc = _invoice()
	return_validation.before_validate(doc)
	assert doc.flags[return_validation.FLAG] is True
	assert _erpnext_validate(doc) is None
	assert erpnext.calls == []


@pytest.mark.parametrize(
	"changes",
	[
		{"skip": 0},  # box not ticked
		{"company": "Globex"},  # e-invoicing not enabled for the company
		{"return_against": None},  # ERPNext does not run the check anyway
		{"doctype": "Purchase Invoice"},
	],
)
def test_everything_else_gets_erpnexts_check(erpnext, changes):
	return_validation.install()  # wrapper present, as after any earlier flagged doc
	doc = _invoice(**changes)
	return_validation.before_validate(doc)
	assert doc.flags[return_validation.FLAG] is False
	with pytest.raises(ReturnedItemsError):
		_erpnext_validate(doc)


def test_documents_without_our_flag_are_checked(erpnext):
	"""Another site's invoice in the same worker, never seen by our hook."""
	return_validation.before_validate(_invoice())
	stranger = frappe._dict(doctype="Sales Invoice", name="OTHER-SITE", flags=frappe._dict())
	with pytest.raises(ReturnedItemsError):
		_erpnext_validate(stranger)


def test_wrapper_is_installed_once(erpnext):
	assert return_validation.install()
	first = erpnext.validate_returned_items
	assert return_validation.install()
	assert erpnext.validate_returned_items is first
	assert first.__wrapped__.__name__ == "validate_returned_items"


def test_missing_erpnext_function_fails_safe(erpnext):
	del erpnext.validate_returned_items
	doc = _invoice()
	return_validation.before_validate(doc)
	return_validation.before_validate(_invoice(name="SINV-RET-2"))
	assert not hasattr(erpnext, "validate_returned_items")  # nothing patched in
	assert len(frappe.calls.errors) == 1  # one Error Log, not one per invoice
