"""The QR code on a Nigerian e-invoice.

NRS gives every taxpayer (on the MBS or integrator dashboard) a public key and
a certificate. The QR holds ``{"irn": "<IRN>.<unix time>", "certificate":
"<certificate>"}`` encrypted with that RSA public key (PKCS#1 v1.5) and
base64-encoded; NRS's verifier decrypts it with the private key. This is the
procedure on the NRS docs' "QR Code" page (openssl pkeyutl -encrypt, whose
default RSA padding is PKCS#1 v1.5).

The public key comes as PEM, or as base64 of the PEM (the form the dashboard's
key file uses); both are accepted.
"""

import base64
import binascii
import json
import time


class QrError(ValueError):
	pass


def load_public_key(public_key):
	from cryptography.hazmat.primitives import serialization

	text = (public_key or "").strip()
	if not text:
		raise QrError("The NRS public key is empty.")
	if "BEGIN" not in text:
		try:
			text = base64.b64decode(text, validate=False).decode("utf-8").strip()
		except (binascii.Error, UnicodeDecodeError):
			raise QrError("The NRS public key is neither PEM nor base64 of a PEM key.")
	try:
		return serialization.load_pem_public_key(text.encode("utf-8"))
	except ValueError as e:
		raise QrError(f"The NRS public key could not be read: {e}")


def qr_plaintext(irn, certificate, timestamp=None):
	if not certificate:
		raise QrError("The NRS certificate is empty.")
	timestamp = int(time.time() if timestamp is None else timestamp)
	return json.dumps({"irn": f"{irn}.{timestamp}", "certificate": certificate}, separators=(",", ":"))


def encrypt_qr_payload(irn, certificate, public_key, timestamp=None):
	"""The base64 string the QR code encodes."""
	from cryptography.hazmat.primitives.asymmetric import padding

	key = load_public_key(public_key)
	data = qr_plaintext(irn, certificate, timestamp).encode("utf-8")
	try:
		encrypted = key.encrypt(data, padding.PKCS1v15())
	except ValueError as e:
		raise QrError(f"The QR data does not fit the NRS key: {e}")
	return base64.b64encode(encrypted).decode("ascii")


def qr_png_data_uri(payload, scale=3):
	"""A PNG data URI of the QR for print formats. Uses pyqrcode and pypng,
	which Frappe already depends on. Returns None when they are missing."""
	if not payload:
		return None
	try:
		import pyqrcode
	except ImportError:
		return None
	return "data:image/png;base64," + pyqrcode.create(payload, error="M").png_as_base64_str(scale=scale)


def nrs_qr_image(doc, scale=3):
	"""Jinja helper for print formats (registered in hooks.py):

	{% if doc.custom_nrs_qr_data %}<img src="{{ nrs_qr_image(doc) }}">{% endif %}
	"""
	payload = doc.get("custom_nrs_qr_data") if hasattr(doc, "get") else None
	return qr_png_data_uri(payload, scale=scale) or ""
