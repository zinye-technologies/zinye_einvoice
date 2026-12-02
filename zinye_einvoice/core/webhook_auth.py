"""Shared checks for the guest webhook listeners.

Every provider calls a guest (allow_guest=True) endpoint, so anyone on the
internet can reach it. The rules here, used by every listener:

1. Refuse oversized bodies before parsing them (``check_body_size``).
2. Know which E-Invoice Settings row the call belongs to before doing any
   work. Providers that sign or authenticate their calls are checked their
   own way (Marmin HMAC, Suntech JWT, A-Cube UAE and KGRN shared token).
   Providers with no documented signature (Flick UAE/Oman, A-Cube Belgium)
   get a per-row random key in the listener URL we register with them
   (``listener_url`` / ``settings_for_url_key``).
3. Only authenticated calls are written to E-Invoice Webhook Log, with the
   stored body capped (``log_webhook``). Refused calls only bump a Redis
   counter and write at most one Error Log per listener per hour
   (``reject``), so a flood of junk costs no database writes.
4. Work triggered by a call is limited to the matched row's company
   (``invoice_for_document``), so one tenant's provider cannot touch
   another company's invoices.
"""

import hmac
from urllib.parse import urlencode

import frappe

SETTINGS = "E-Invoice Settings"
KEY_FIELD = "webhook_listener_key"
KEY_PARAM = "key"

MAX_BODY_BYTES = 2 * 1024 * 1024  # a UBL invoice with attachments is well under this
LOG_BODY_CHARS = 64 * 1024  # what E-Invoice Webhook Log keeps of a body
REJECT_LOG_EVERY_SEC = 60 * 60


# ---------------------------------------------------------------- listener key
def new_listener_key():
	return frappe.generate_hash(length=40)


def _plain_password(settings, fieldname):
	"""A Password field's real value, whether the doc was just edited (plain
	text on the object) or loaded from the database (shown as asterisks)."""
	value = settings.get(fieldname)
	if value and set(value) != {"*"}:
		return value
	if not getattr(settings, "name", None) or not hasattr(settings, "get_password"):
		return None
	return settings.get_password(fieldname, raise_exception=False)


def listener_key(settings):
	return _plain_password(settings, KEY_FIELD)


def listener_url(path, settings, **params):
	"""Absolute URL of a listener with this row's key appended. Without a key
	(row never saved since this change) the plain URL is returned; saving
	the row generates one."""
	url = frappe.utils.get_url(path)
	key = listener_key(settings)
	if key:
		params[KEY_PARAM] = key
	return f"{url}?{urlencode(params)}" if params else url


def without_key(url):
	"""URL with the key dropped, for comparing or showing registered URLs."""
	return (url or "").split("?", 1)[0]


def settings_for_url_key(providers, key=None):
	"""The enabled E-Invoice Settings row (of one of ``providers``) whose
	listener key matches the request's ``?key=``, or None."""
	key = key if key is not None else frappe.form_dict.get(KEY_PARAM)
	if not key or not isinstance(key, str):
		return None
	return settings_for_secret(providers, key, fieldname=KEY_FIELD)


def settings_for_secret(providers, presented, fieldname="webhook_secret"):
	"""Constant-time compare ``presented`` against ``fieldname`` of every
	enabled row of ``providers``; return the matching row or None."""
	if not presented:
		return None
	if isinstance(providers, str):
		providers = [providers]
	rows = frappe.get_all(
		SETTINGS, filters={"provider": ["in", list(providers)], "enabled": 1}, pluck="name"
	)
	match = None
	for name in rows:
		settings = frappe.get_doc(SETTINGS, name)
		secret = _plain_password(settings, fieldname)
		# no early return: every row is compared, so timing says nothing
		if secret and hmac.compare_digest(str(secret), str(presented)) and match is None:
			match = settings
	return match


# ---------------------------------------------------------------- request guards
def check_body_size():
	"""True when the request body is small enough to read. Sets 413 otherwise."""
	length = getattr(frappe.request, "content_length", None) or 0
	if length > MAX_BODY_BYTES:
		frappe.local.response["http_status_code"] = 413
		return False
	return True


def reject(listener, reason, status=401):
	"""Refuse a call without writing to the database (except one Error Log
	per listener per hour, with the count since the last one)."""
	cache = frappe.cache()
	counter = f"einvoice_webhook_rejected:{listener}"
	count = cache.get_value(counter) or 0
	cache.set_value(counter, count + 1, expires_in_sec=REJECT_LOG_EVERY_SEC * 24)

	marker = f"einvoice_webhook_rejected_logged:{listener}"
	if not cache.get_value(marker):
		cache.set_value(marker, 1, expires_in_sec=REJECT_LOG_EVERY_SEC)
		frappe.log_error(
			f"{listener}: refused a webhook call ({reason}). "
			f"Refused calls so far (counter resets after a quiet day): {count + 1}. "
			"Further refusals in the next hour are counted, not logged.",
			"E-Invoice Webhook Refused",
		)
	frappe.local.response["http_status_code"] = status
	return {"acknowledged": False}


def rejected_count(listener):
	return frappe.cache().get_value(f"einvoice_webhook_rejected:{listener}") or 0


# ---------------------------------------------------------------- after auth
def log_webhook(settings=None, **fields):
	"""Insert an E-Invoice Webhook Log for an authenticated call, with the
	stored body capped at LOG_BODY_CHARS."""
	body = fields.get("webhook_response")
	if isinstance(body, bytes):
		body = body.decode("utf-8", errors="replace")
	if body and len(body) > LOG_BODY_CHARS:
		body = body[:LOG_BODY_CHARS] + "\n... [truncated]"
	fields["webhook_response"] = body
	if settings is not None:
		fields.setdefault("company", settings.get("company"))
		if not fields.get("participant_id"):
			fields["participant_id"] = settings.get("participant_id")
	doc = frappe.get_doc({"doctype": "E-Invoice Webhook Log", **fields})
	doc.insert(ignore_permissions=True)
	return doc


def invoice_for_document(document_id, company=None, doctypes=("Sales Invoice", "Purchase Invoice")):
	"""(doctype, name) of the invoice carrying ``document_id``, limited to
	``company`` when given, or (None, None)."""
	if not document_id:
		return None, None
	filters = {"custom_document_id": document_id}
	if company:
		filters["company"] = company
	for doctype in doctypes:
		name = frappe.db.get_value(doctype, filters, "name")
		if name:
			return doctype, name
	return None, None
