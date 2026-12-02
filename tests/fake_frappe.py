"""A small in-memory stand-in for the parts of ``frappe`` that the pure
e-invoicing code (numbers, codes, profiles, the UBL builder) touches.

It lets those modules be unit-tested with plain pytest, without a bench,
MariaDB or Redis. Integration behaviour (hooks, doctypes, adapters talking to
providers) still belongs in Frappe's own test runner.

Usage (see tests/conftest.py, which installs it automatically):

    from tests.fake_frappe import store
    store.add("Company", "Acme", company_name="Acme", tax_id="BE0123456789")
"""

import datetime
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


class StoredDoc(_dict):
	"""A document from the store: also has db_set and get_password, like a
	real Document. Password values are given as ``<field>`` in the store;
	the field itself reads as asterisks, as when Frappe loads a document."""

	def get_password(self, fieldname, raise_exception=True):
		return self.get(f"_password_{fieldname}")

	def db_set(self, fieldname, value=None, update_modified=True, **kwargs):
		sys.modules["frappe"].db.set_value(self.doctype, self.name, fieldname, value)


class Store:
	"""Documents by (doctype, name)."""

	def __init__(self):
		self.docs = {}
		self.inserted = {}

	def reset(self):
		self.docs.clear()
		self.inserted.clear()

	def add(self, doctype, name, passwords=None, **fields):
		"""passwords: {fieldname: value} for Password fields (see StoredDoc)."""
		for fieldname, value in (passwords or {}).items():
			fields[f"_password_{fieldname}"] = value
			fields[fieldname] = "*" * len(value) if value else None
		doc = StoredDoc(doctype=doctype, name=name, **fields)
		self.docs[(doctype, name)] = doc
		return doc

	def find(self, doctype, filters):
		for (dt, _name), doc in self.docs.items():
			if dt == doctype and all(doc.get(k) == v for k, v in filters.items()):
				yield doc


store = Store()

# frappe.utils.now_datetime() in tests: fixed, so retry times are predictable
NOW = datetime.datetime(2026, 12, 2, 12, 0, 0)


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

	def set_value(self, doctype, name, fieldname, value=None, update_modified=True):
		doc = store.docs[(doctype, name)]
		values = fieldname if isinstance(fieldname, dict) else {fieldname: value}
		doc.update(values)
		self.writes.append((doctype, name, dict(values)))

	def commit(self):
		self.commits += 1

	def rollback(self):
		self.rollbacks += 1

	def reset(self):
		self.writes = []
		self.commits = 0
		self.rollbacks = 0


def _matches(value, condition):
	if not isinstance(condition, list):
		return value == condition
	op, operand = condition
	if op == "in":
		return value in operand
	if op == "<=":
		return value is not None and value <= operand
	if op == ">=":
		return value is not None and value >= operand
	raise NotImplementedError(op)


def _get_all(doctype, filters=None, pluck=None, limit=None, **kwargs):
	rows = [
		doc
		for (dt, _name), doc in store.docs.items()
		if dt == doctype and all(_matches(doc.get(k), c) for k, c in (filters or {}).items())
	]
	rows = rows[:limit] if limit else rows
	return [r.get(pluck) for r in rows] if pluck else rows


class _Cache:
	"""The few Redis calls the app makes (frappe.cache())."""

	def __init__(self):
		self.data = {}
		self.ttl = {}

	def make_key(self, key):
		return f"test.local|{key}"

	def set(self, key, value, nx=False, ex=None):
		if nx and key in self.data:
			return None
		self.data[key] = value
		return True

	def delete(self, key):
		self.data.pop(key, None)

	# frappe.cache().get_value / set_value / delete_value: the site-prefixed API
	def get_value(self, key, *args, **kwargs):
		return self.data.get(self.make_key(key))

	def set_value(self, key, value, expires_in_sec=None, *args, **kwargs):
		self.data[self.make_key(key)] = value
		self.ttl[self.make_key(key)] = expires_in_sec

	def delete_value(self, key, *args, **kwargs):
		self.data.pop(self.make_key(key), None)


class Recorder:
	"""Collects calls to frappe.enqueue, frappe.log_error, etc. for asserts."""

	def __init__(self):
		self.reset()

	def reset(self):
		self.enqueued = []
		self.errors = []
		self.realtime = []


def _throw(msg, exc=ValidationError, title=None, **kwargs):
	raise exc(msg)


class NewDoc(_dict):
	"""frappe.get_doc({...}) result: insert() files it in the store."""

	def insert(self, ignore_permissions=False, **kwargs):
		inserted = store.inserted.setdefault(self.doctype, [])
		self.name = self.get("name") or f"{self.doctype}-{len(inserted) + 1}"
		inserted.append(self)
		store.docs[(self.doctype, self.name)] = StoredDoc(self)
		return self

	def db_set(self, fieldname, value=None, **kwargs):
		self[fieldname] = value


class Request:
	"""frappe.request: body, headers, content length."""

	def __init__(self, body=b"", headers=None):
		self.body = body if isinstance(body, bytes) else body.encode()
		self.headers = dict(headers or {})
		self.content_length = len(self.body)

	def get_data(self, as_text=False):
		return self.body.decode() if as_text else self.body


def _get_doc(doctype, name=None):
	if isinstance(doctype, dict):
		return NewDoc(doctype)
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
	frappe.flags = _dict()
	frappe.conf = _dict()
	frappe.db.reset()
	frappe.get_all = _get_all
	frappe.get_list = _get_all
	cache = _Cache()
	frappe.cache = lambda: cache
	frappe.calls = calls = Recorder()
	frappe.enqueue = lambda method, **kwargs: calls.enqueued.append((method, kwargs))
	frappe.log_error = lambda message=None, title=None, **k: calls.errors.append((title, message))
	frappe.get_traceback = lambda *a, **k: "Traceback (fake)"
	frappe.publish_realtime = lambda *a, **k: calls.realtime.append((a, k))
	frappe.form_dict = _dict()
	frappe.request = Request()
	frappe.get_request_header = lambda key, default=None: frappe.request.headers.get(key, default)
	frappe.local.response = _dict()
	frappe.generate_hash = lambda txt=None, length=56: ("h" * length)
	frappe.scrub = lambda text: (text or "").replace(" ", "_").lower()

	utils = types.ModuleType("frappe.utils")
	utils.strip_html = lambda text: re.sub(r"<[^>]+>", "", text or "")
	utils.flt = lambda value, precision=None: (
		round(float(value or 0), precision) if precision is not None else float(value or 0)
	)
	utils.cint = lambda value: int(value or 0)
	utils.now_datetime = lambda: NOW
	utils.add_to_date = lambda date, days=0, hours=0, minutes=0, seconds=0, **k: (
		date + datetime.timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
	)
	utils.getdate = lambda value=None: (
		datetime.date.fromisoformat(str(value)[:10]) if value else NOW.date()
	)
	utils.get_time = lambda value: datetime.time.fromisoformat(str(value))
	utils.get_datetime = lambda value=None: (
		datetime.datetime.fromisoformat(str(value)) if value else NOW
	)
	utils.get_url = lambda path="": "https://tenant.example.com" + (path or "")
	utils.__path__ = []
	frappe.utils = utils

	file_manager = types.ModuleType("frappe.utils.file_manager")
	file_manager.save_file = lambda fname, content, dt, dn, is_private=0, **k: _dict(
		file_url=f"/private/files/{fname}"
	)
	rate_limiter = types.ModuleType("frappe.rate_limiter")
	rate_limiter.rate_limit = lambda *a, **k: (lambda fn: fn)
	frappe._extra_modules = {
		"frappe.utils.file_manager": file_manager,
		"frappe.rate_limiter": rate_limiter,
	}

	return frappe, utils


def reset():
	"""Between tests (conftest.py): empty the store and forget recorded calls."""
	store.reset()
	frappe = sys.modules.get("frappe")
	if getattr(frappe, "_is_fake", False):
		frappe.db.reset()
		frappe.calls.reset()
		frappe.cache().data.clear()
		frappe.flags.clear()
		frappe.conf.clear()
		frappe.local.message_log.clear()
		frappe.local.response = _dict()
		frappe.form_dict = _dict()
		frappe.request = Request()


def install():
	if "frappe" in sys.modules and not getattr(sys.modules["frappe"], "_is_fake", False):
		return  # a real frappe is importable (e.g. inside a bench); leave it alone
	frappe, utils = build_module()
	frappe._is_fake = True
	sys.modules["frappe"] = frappe
	sys.modules["frappe.utils"] = utils
	sys.modules.update(frappe._extra_modules)
