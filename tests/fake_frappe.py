"""A small in-memory stand-in for the parts of ``frappe`` that the pure
e-invoicing code (numbers, codes, profiles, the UBL builder) touches.

It lets those modules be unit-tested with plain pytest, without a bench,
MariaDB or Redis. Integration behaviour (hooks, doctypes, adapters talking to
providers) still belongs in Frappe's own test runner.

Usage (see tests/conftest.py, which installs it automatically):

    from tests.fake_frappe import store
    store.add("Company", "Acme", company_name="Acme", tax_id="BE0123456789")
"""

import json
import re
import sys
import types


class ValidationError(Exception):
	pass


class _dict(dict):
	"""frappe._dict: a dict with attribute access; missing keys read as None."""

	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError:
			if key.startswith("__"):
				raise AttributeError(key)
			return None

	def __setattr__(self, key, value):
		self[key] = value

	def get(self, key, default=None):
		value = super().get(key, default)
		return default if value is None else value


class Doc:
	"""A document-like object (frappe.model.document.Document): attribute
	access plus ``get``. Unlike _dict it can hold a field called ``items``."""

	def __init__(self, **fields):
		self.__dict__.update(fields)

	def __getattr__(self, key):
		if key.startswith("__"):
			raise AttributeError(key)
		return None

	def get(self, key, default=None):
		value = self.__dict__.get(key)
		return default if value is None else value

	def update(self, fields):
		self.__dict__.update(fields)


class Store:
	"""Documents by (doctype, name)."""

	def __init__(self):
		self.docs = {}

	def reset(self):
		self.docs.clear()

	def add(self, doctype, name, **fields):
		doc = _dict(doctype=doctype, name=name, **fields)
		self.docs[(doctype, name)] = doc
		return doc

	def find(self, doctype, filters):
		for (dt, _name), doc in self.docs.items():
			if dt == doctype and all(doc.get(k) == v for k, v in filters.items()):
				yield doc


store = Store()


def _pick(doc, fieldname, as_dict):
	if isinstance(fieldname, (list, tuple)):
		values = {f: doc.get(f) for f in fieldname}
		return _dict(values) if as_dict else tuple(values.values())
	return doc.get(fieldname)


class _DB:
	def exists(self, doctype, name=None):
		if isinstance(name, dict):
			return next((d.name for d in store.find(doctype, name)), None)
		return name if (doctype, name) in store.docs else None

	def get_value(self, doctype, name, fieldname="name", as_dict=False, order_by=None, **kwargs):
		if isinstance(name, dict):
			doc = next(iter(store.find(doctype, name)), None)
		else:
			doc = store.docs.get((doctype, name))
		if doc is None:
			return None
		return _pick(doc, fieldname, as_dict)


def _throw(msg, exc=ValidationError, title=None, **kwargs):
	raise exc(msg)


def _get_doc(doctype, name=None):
	if isinstance(doctype, dict):
		return _dict(doctype)
	doc = store.docs.get((doctype, name))
	if doc is None:
		raise ValidationError(f"{doctype} {name} not found")
	return doc


def _parse_json(value):
	return json.loads(value) if isinstance(value, str) else value


class _Meta:
	def has_field(self, fieldname):
		return False

	def get_field(self, fieldname):
		return None


def build_module():
	frappe = types.ModuleType("frappe")
	frappe.__path__ = []  # a package, so "frappe.utils" can be imported
	frappe._dict = _dict
	frappe.ValidationError = ValidationError
	frappe.PermissionError = type("PermissionError", (ValidationError,), {})
	frappe._ = lambda text, *a, **k: text
	frappe.throw = _throw
	frappe.msgprint = lambda *a, **k: None
	frappe.get_doc = _get_doc
	frappe.get_cached_doc = _get_doc
	frappe.db = _DB()
	frappe.get_cached_value = lambda doctype, name, fieldname: frappe.db.get_value(doctype, name, fieldname)
	frappe.get_meta = lambda doctype: _Meta()
	frappe.parse_json = _parse_json
	frappe.as_json = lambda obj, indent=1: json.dumps(obj, indent=indent, default=str)
	frappe.whitelist = lambda *a, **k: lambda fn: fn
	frappe.local = types.SimpleNamespace(site="test.local", message_log=[])

	utils = types.ModuleType("frappe.utils")
	utils.strip_html = lambda text: re.sub(r"<[^>]+>", "", text or "")
	utils.flt = lambda value, precision=None: (
		round(float(value or 0), precision) if precision is not None else float(value or 0)
	)
	utils.cint = lambda value: int(value or 0)
	frappe.utils = utils

	return frappe, utils


def install():
	if "frappe" in sys.modules and not getattr(sys.modules["frappe"], "_is_fake", False):
		return  # a real frappe is importable (e.g. inside a bench); leave it alone
	frappe, utils = build_module()
	frappe._is_fake = True
	sys.modules["frappe"] = frappe
	sys.modules["frappe.utils"] = utils
