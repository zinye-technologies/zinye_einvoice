"""NrsApiAdapter: sending to an NRS-shaped API (validate, then sign).

Both routes to NRS speak the same API: MBS itself, and the accredited
System Integrators / Access Point Providers that pass the NRS JSON through
unchanged. A provider adapter subclasses NrsApiAdapter and supplies only
``get_auth_headers`` (and, if it differs, the base URL or the paths).

One send (``submit_invoice``, called by the background worker in
core/send.py):

1. The IRN is built and stored on the invoice before anything is sent, so
   every retry sends the same IRN.
2. If the invoice already had an IRN (an earlier attempt), NRS is asked
   first whether it already has it (``confirm``). If it does, the earlier
   attempt went through and nothing is sent again.
3. POST validate, then POST sign. 201 from sign = cleared.
4. On success the QR payload is encrypted with the taxpayer's NRS key and
   stored on the invoice for the print format.

Settings used (E-Invoice Settings, Nigerian fields from
countries/ng/fixtures): Base URL, API Key / API Secret, NRS Business ID,
NRS Service ID, NRS Public Key, NRS Certificate.
"""

import json

import frappe
import requests
from frappe import _

from zinye_einvoice.core.base import BaseAdapter
from zinye_einvoice.countries.ng.nrs import codes as nrs_codes
from zinye_einvoice.countries.ng.nrs.irn import IrnError, build_irn
from zinye_einvoice.countries.ng.nrs.payload import build_invoice
from zinye_einvoice.countries.ng.nrs.qr import QrError, encrypt_qr_payload, load_public_key

TIMEOUT = 30


def _body(r):
	try:
		return r.json()
	except Exception:
		return r.text


def _find_status(body):
	"""An NRS status word from a confirm / webhook body, wherever it sits."""
	if not isinstance(body, dict):
		return None
	for container in (body.get("data"), body):
		if isinstance(container, dict):
			for key in ("invoice_status", "status"):
				value = container.get(key)
				if isinstance(value, str) and value.strip().lower() in nrs_codes.NRS_STATUS_MAP:
					return value.strip().lower()
	return None


class NrsApiAdapter(BaseAdapter):
	# The cleared invoice is the ERPNext invoice plus IRN and QR; there is no
	# provider XML / PDF to fetch, and nothing for status sync to wait for.
	AUTO_FETCH_DOCUMENTS_ON_SUBMIT = False
	ATTACH_DOCUMENTS_IN_SYNC = False
	HAS_PROVIDER_DOCUMENTS = False
	FINAL_REPORTING_STATUSES = ("reported", "rejected", "failed", "cancelled")

	PROVIDER_NAME = "NRS"  # for messages
	# MBS test mode and production mode have their own Business ID, Service
	# ID and crypto keys; the sandbox copies are custom_sandbox_nrs_*
	# (core/environments.py).
	ENVIRONMENT_FIELDS = (
		"custom_nrs_business_id",
		"custom_nrs_service_id",
		"custom_nrs_public_key",
		"custom_nrs_certificate",
		"custom_nrs_report_base_url",  # portal "Report Base URL"; not called yet
	)
	# NRS only accepts calls from whitelisted server IPs (portal, API Integration).
	REQUIRES_IP_WHITELIST = True
	PATH_PREFIX = ""  # an APP that serves the NRS paths under its own prefix sets this

	# ---------------------------------------------------------- subclass hooks
	def get_auth_headers(self, extra=None):
		self._not_supported("Authentication")

	# ---------------------------------------------------------- plumbing
	@classmethod
	def prepare_settings(cls, settings):
		"""Accept the whole crypto_keys.txt pasted into an NRS Public Key field
		(production or sandbox): keep its public_key there and move its
		certificate to the matching NRS Certificate field."""
		for key_field, cert_field in CRYPTO_KEY_FIELDS:
			keys = parse_crypto_keys(settings.get(key_field))
			if not keys:
				continue
			if keys.get("public_key"):
				setattr(settings, key_field, keys["public_key"])
			if keys.get("certificate"):
				setattr(settings, cert_field, keys["certificate"])

	def api_url(self, path):
		base = self.get_base_url()
		if not base:
			frappe.throw(
				_("Set the Base URL on E-Invoice Settings {0} (from your {1} dashboard).").format(
					self.settings.name, self.PROVIDER_NAME
				)
			)
		return f"{base}{self.PATH_PREFIX}{path}"

	def _request(self, method, path, **kwargs):
		headers = {"Accept": "application/json", **(self.get_auth_headers() or {})}
		if "json" in kwargs:
			headers["Content-Type"] = "application/json"
		return requests.request(method, self.api_url(path), headers=headers, timeout=TIMEOUT, **kwargs)

	def _password(self, fieldname):
		getter = getattr(self.settings, "get_password", None)
		value = getter(fieldname, raise_exception=False) if getter else self.settings.get(fieldname)
		return (value or "").strip()

	def nrs_config(self):
		"""The taxpayer's NRS identifiers and keys; throws naming everything missing."""
		config = {
			"business_id": (self.settings.get("custom_nrs_business_id") or "").strip(),
			"service_id": (self.settings.get("custom_nrs_service_id") or "").strip(),
			"public_key": (self.settings.get("custom_nrs_public_key") or "").strip(),
			"certificate": self._password("custom_nrs_certificate"),
		}
		labels = {
			"business_id": _("NRS Business ID"),
			"service_id": _("NRS Service ID"),
			"public_key": _("NRS Public Key"),
			"certificate": _("NRS Certificate"),
		}
		missing = [labels[k] for k, v in config.items() if not v]
		if missing:
			frappe.throw(
				_("Fill these on E-Invoice Settings {0}: {1}.").format(self.settings.name, ", ".join(missing))
			)
		try:
			load_public_key(config["public_key"])
		except QrError as e:
			frappe.throw(str(e))
		return config

	# ---------------------------------------------------------- IRN and QR
	def ensure_irn(self, doc, service_id):
		"""The invoice's IRN, created and stored on first use. Returns (irn, created)."""
		irn = (doc.get("custom_nrs_irn") or "").strip()
		if irn:
			return irn, False
		try:
			irn = build_irn(doc.name, service_id, doc.posting_date)
		except IrnError as e:
			frappe.throw(str(e))
		frappe.db.set_value(doc.doctype, doc.name, "custom_nrs_irn", irn, update_modified=False)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit (the IRN must survive a failed send)
		doc.custom_nrs_irn = irn
		return irn, True

	def store_qr(self, doc, irn, config):
		"""Encrypt and store the QR payload. The invoice is already cleared, so a
		failure here is logged, never raised; Regenerate QR can redo it."""
		try:
			payload = encrypt_qr_payload(irn, config["certificate"], config["public_key"])
			frappe.db.set_value(doc.doctype, doc.name, "custom_nrs_qr_data", payload, update_modified=False)
			doc.custom_nrs_qr_data = payload
		except Exception:
			frappe.log_error(frappe.get_traceback(), f"NRS QR Error - {doc.name}")

	# ---------------------------------------------------------- after signing
	def record_payment_status(self, doc, status):
		"""Store the payment status the signed invoice carried (e.g. PAID for a
		POS sale paid at the till), so the form shows what NRS holds and a
		later payment sync compares against it."""
		from zinye_einvoice.countries.ng.nrs.payments import FIELD, _site_sends_to_nrs

		if not status or not _site_sends_to_nrs():
			return
		frappe.db.set_value(doc.doctype, doc.name, FIELD, status, update_modified=False)
		setattr(doc, FIELD, status)

	def transmit(self, doc, irn):
		"""Ask NRS to deliver the signed invoice to the buyer. The invoice is
		already cleared, so a failure never un-clears it; Transmit to Buyer on
		the form retries. Returns (ok, message).

		NRS answers 403 "user does not have access to this resource" when the
		API key may not transmit (seen in the sandbox with a self-integrating
		taxpayer's MBS keys): that is not logged as an error."""
		if doc.get("custom_nrs_transmitted"):
			return True, _("Already sent to the buyer.")
		try:
			r = self._request("POST", nrs_codes.TRANSMIT_PATH.format(irn=irn))
		except Exception:
			frappe.log_error(frappe.get_traceback(), f"NRS Transmit Error - {doc.name}")
			return False, _("NRS could not be reached. See the Error Log (NRS Transmit Error).")
		if r.status_code == 403:
			return False, _(
				"NRS does not let this API key transmit invoices to buyers (HTTP 403). "
				"Transmission needs an access point, or that permission from NRS."
			)
		if not r.ok:
			frappe.log_error(
				f"HTTP {r.status_code}: {json.dumps(_body(r), default=str)[:2000]}",
				f"NRS Transmit Error - {doc.name}",
			)
			return False, _("NRS refused the transmit (HTTP {0}). See the Error Log.").format(r.status_code)
		frappe.db.set_value(doc.doctype, doc.name, "custom_nrs_transmitted", 1, update_modified=False)
		doc.custom_nrs_transmitted = 1
		return True, _("Sent to the buyer through NRS.")

	def update_payment_status(self, irn, status, reference=None, amount=None):
		"""PATCH the invoice's payment status at NRS. Returns (http status, body)."""
		if status not in nrs_codes.PAYMENT_UPDATE_STATUSES:
			frappe.throw(_("Unknown NRS payment status {0}.").format(status))
		body = {"payment_status": status}
		if reference:
			body["reference"] = reference
		if status == nrs_codes.PAYMENT_PARTIAL:
			body["amount"] = float(amount or 0)
		r = self._request("PATCH", nrs_codes.UPDATE_PATH.format(irn=irn), json=body)
		return r.status_code, _body(r)

	# ---------------------------------------------------------- send
	def confirm(self, irn):
		"""(http status, body) of NRS's confirm call for an IRN."""
		r = self._request("GET", nrs_codes.CONFIRM_PATH.format(irn=irn))
		return r.status_code, _body(r)

	def _already_signed(self, irn):
		"""None when NRS doesn't have the IRN; else (status, body) to return."""
		status_code, body = self.confirm(irn)
		if status_code in (400, 404):
			return None
		if status_code != 200:
			return status_code, {"step": "confirm", "irn": irn, "response": body}
		mapped = nrs_codes.NRS_STATUS_MAP.get(_find_status(body) or "", "reported")
		if mapped in ("reported", "pending"):
			return 200, {"irn": irn, "already_signed": True, "response": body}
		return 409, {"step": "confirm", "irn": irn, "status": mapped, "response": body}

	def submit_invoice(self, doctype, doc, json_data=None):
		if doctype != "Sales Invoice":
			self._not_supported(_("Sending purchase invoices"))
		config = self.nrs_config()
		irn, created = self.ensure_irn(doc, config["service_id"])

		if not created:
			done = self._already_signed(irn)
			if done is not None:
				if done[0] == 200:
					self.store_qr(doc, irn, config)
					self.transmit(doc, irn)
				return done

		payload = json_data or build_invoice(doc, self.profile, irn, config["business_id"])
		self.save_outgoing_payload(doc, payload)

		r = self._request("POST", nrs_codes.VALIDATE_PATH, json=payload)
		if not r.ok:
			return r.status_code, {"step": "validate", "irn": irn, "response": _body(r)}

		r = self._request("POST", nrs_codes.SIGN_PATH, json=payload)
		if r.status_code in (200, 201):
			self.store_qr(doc, irn, config)
			self.record_payment_status(doc, payload.get("payment_status"))
			self.transmit(doc, irn)
			return 201, {"irn": irn, "signed": True, "response": _body(r)}
		if r.status_code == 409:
			# Duplicate IRN: an earlier sign went through after all.
			done = self._already_signed(irn)
			if done is not None and done[0] == 200:
				self.store_qr(doc, irn, config)
				self.transmit(doc, irn)
				return done
		return r.status_code, {"step": "sign", "irn": irn, "response": _body(r)}

	def parse_submit_response(self, status_code, response_data):
		body = response_data if isinstance(response_data, dict) else {}
		success = status_code in (200, 201) and bool(body.get("irn"))
		return {
			"document_id": body.get("irn") if success else None,
			"reporting_status": "reported" if success else None,
			"exchange_status": None,
			"success": success,
		}

	# ---------------------------------------------------------- status
	def get_document_status(self, doctype, doc):
		irn = (doc.get("custom_nrs_irn") or doc.get("custom_document_id") or "").strip()
		if not irn:
			frappe.throw(_("{0} has no IRN yet. Send it to NRS first.").format(doc.name))
		status_code, body = self.confirm(irn)
		return {"http_status": status_code, "response": body}

	def get_status_from_document_status(self, body):
		status = _find_status(body)
		if status:
			return nrs_codes.NRS_STATUS_MAP.get(status)
		# /confirm returns the invoice itself (issue_date, payment_status,
		# transmitted, delivered) once NRS has it: that is cleared.
		if isinstance(body, dict) and isinstance(body.get("data"), dict) and body["data"].get("issue_date"):
			return "reported"
		return None

	# ---------------------------------------------------------- settings buttons
	def _auth_check(self, config):
		"""GET /confirm for an IRN that cannot exist; only the keys are tested."""
		irn = f"{nrs_codes.AUTH_CHECK_INVOICE_NO}-{config['service_id']}-{nrs_codes.AUTH_CHECK_DATE}"
		return self._request("GET", nrs_codes.CONFIRM_PATH.format(irn=irn))

	def verify_auth(self):
		ok, message = False, ""
		try:
			config = self.nrs_config()
			r = self._auth_check(config)
			ok, message = auth_check_result(r.status_code, _body(r))
		except Exception as e:
			frappe.log_error(frappe.get_traceback(), f"{self.PROVIDER_NAME} Verify Error")
			message = str(e)

		try:
			self.settings.db_set("last_test_status", "Passed" if ok else "Failed")
			self.settings.db_set("last_test_on", frappe.utils.now_datetime())
		except Exception:
			pass
		return {"status": "success" if ok else "error", "message": message}

	def get_participant_details(self):
		r = self._auth_check(self.nrs_config())
		return {"http_status": r.status_code, "response": _body(r)}


@frappe.whitelist(methods=["POST"])
def regenerate_qr(invoice_name: str):
	"""Button: rebuild the QR payload of a cleared Nigerian invoice (for
	example after the NRS keys were renewed)."""
	from zinye_einvoice.core.permissions import load_invoice
	from zinye_einvoice.core.provider_settings import get_active_provider_settings
	from zinye_einvoice.core.registry import get_adapter

	doc = load_invoice("Sales Invoice", invoice_name, "write")
	irn = (doc.get("custom_nrs_irn") or "").strip()
	if not irn or (doc.get("custom_reporting_status") or "").lower() != "reported":
		frappe.throw(_("{0} is not cleared by NRS yet.").format(doc.name))
	adapter = get_adapter(get_active_provider_settings(doc.company))
	if not isinstance(adapter, NrsApiAdapter):
		frappe.throw(_("{0} is not sent through NRS.").format(doc.name))
	config = adapter.nrs_config()
	payload = encrypt_qr_payload(irn, config["certificate"], config["public_key"])
	frappe.db.set_value("Sales Invoice", doc.name, "custom_nrs_qr_data", payload, update_modified=False)
	return {"irn": irn}


@frappe.whitelist(methods=["POST"])
def transmit_to_buyer(invoice_name: str):
	"""Button: (re)send a cleared invoice to the buyer through NRS."""
	doc, adapter, irn = _cleared_nrs_invoice(invoice_name)
	ok, message = adapter.transmit(doc, irn)
	if not ok:
		frappe.throw(message)
	return {"irn": irn, "transmitted": True}


def _cleared_nrs_invoice(invoice_name):
	from zinye_einvoice.core.permissions import load_invoice
	from zinye_einvoice.core.provider_settings import get_active_provider_settings
	from zinye_einvoice.core.registry import get_adapter

	doc = load_invoice("Sales Invoice", invoice_name, "write")
	irn = (doc.get("custom_nrs_irn") or "").strip()
	if not irn or (doc.get("custom_reporting_status") or "").lower() != "reported":
		frappe.throw(_("{0} is not cleared by NRS yet.").format(doc.name))
	adapter = get_adapter(get_active_provider_settings(doc.company))
	if not isinstance(adapter, NrsApiAdapter):
		frappe.throw(_("{0} is not sent through NRS.").format(doc.name))
	return doc, adapter, irn


# (public key field, certificate field), production then sandbox
CRYPTO_KEY_FIELDS = (
	("custom_nrs_public_key", "custom_nrs_certificate"),
	("custom_sandbox_nrs_public_key", "custom_sandbox_nrs_certificate"),
)


def parse_crypto_keys(text):
	"""The NRS crypto_keys.txt content ({"public_key": ..., "certificate": ...})
	as a dict, or None when ``text`` is not that JSON."""
	import json

	text = (text or "").strip()
	if not text.startswith("{"):
		return None
	try:
		data = json.loads(text)
	except ValueError:
		return None
	if not isinstance(data, dict):
		return None
	out = {
		k: (data.get(k) or "").strip() for k in ("public_key", "certificate") if isinstance(data.get(k), str)
	}
	return out or None


def auth_check_result(status, body):
	"""(ok, message) for the /confirm probe of an IRN that cannot exist.

	Only an NRS JSON answer that is about the IRN (404, or 200/4xx not about
	the key) means the key and secret were accepted. NRS rejects bad keys with
	400 "unable to validate api key" (also when no key is sent), and the MBS
	web portal host answers every path with an HTML page."""
	if not isinstance(body, dict):
		return False, _(
			"HTTP {0} with no NRS API answer. Check Base URL: it must be the NRS API, not the MBS portal."
		).format(status)
	text = json.dumps(body).lower()
	if status in (401, 403) or "api key" in text or "api secret" in text or "unauthori" in text:
		return False, _("NRS refused the API key or secret (HTTP {0}): {1}").format(status, text[:300])
	if "no route" in text:
		return False, _(
			"HTTP {0}: this Base URL does not serve the NRS e-invoice API (no route for /api/v1/invoice/...)."
		).format(status)
	if status >= 500:
		return False, _("NRS is not answering (HTTP {0}). Try again later.").format(status)
	if status in (200, 404) or 400 <= status < 500:
		return True, _("Connected. NRS accepted the API key and secret.")
	return False, _("Unexpected answer from NRS (HTTP {0}): {1}").format(status, text[:300])
