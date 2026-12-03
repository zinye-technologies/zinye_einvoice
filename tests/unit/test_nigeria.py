"""Nigeria (NRS MBS): IRN, QR, the NRS invoice JSON, the profile rules and
the validate -> sign flow shared by the Nigerian provider adapters."""

import base64
import json

import frappe
import pytest

from tests.fake_frappe import Doc, ValidationError, _dict, store
from zinye_einvoice.countries.ng.nrs import client
from zinye_einvoice.countries.ng.nrs.irn import IrnError, build_irn, is_valid_irn
from zinye_einvoice.countries.ng.nrs.payload import build_invoice, phone, time_of_day
from zinye_einvoice.countries.ng.nrs.qr import QrError, encrypt_qr_payload, qr_plaintext
from zinye_einvoice.countries.ng.profile import NgProfile
from zinye_einvoice.countries.ng.providers.nrs_mbs.adapter import NrsMbsAdapter

SI = "Sales Invoice"


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def rsa_keys():
	from cryptography.hazmat.primitives import serialization
	from cryptography.hazmat.primitives.asymmetric import rsa

	private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
	pem = private.public_key().public_bytes(
		serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
	)
	return private, pem.decode(), base64.b64encode(pem).decode()


def decrypt(private, payload):
	from cryptography.hazmat.primitives.asymmetric import padding

	return json.loads(private.decrypt(base64.b64decode(payload), padding.PKCS1v15()))


@pytest.fixture
def ng():
	store.add(
		"Company",
		"Zinye NG",
		company_name="Zinye NG Ltd",
		tax_id="12345678-0001",
		email="ar@zinye.test",
		phone_no="0803 123 4567",
	)
	store.add(
		"Address",
		"ZN-Office",
		address_line1="1 Allen Avenue",
		city="Ikeja",
		state="Lagos",
		custom_lga="NG-LA-IKJ",
		pincode="100001",
		country="Nigeria",
	)
	store.add(
		"Customer", "Buyer Ltd", customer_name="Buyer Ltd", tax_id="87654321-0001", email_id="ap@buyer.test"
	)
	store.add(
		"Address", "BL-Office", address_line1="2 Wuse Road", city="Abuja", state="FCT", country="Nigeria"
	)
	store.add("Customer", "Walk-in", customer_name="Walk-in", custom_is_b2c_customer=1)
	store.add(
		"Customer",
		"No TIN Ltd",
		customer_name="No TIN Ltd",
		custom_rc_number="RC 1234567",
		email_id="a@b.test",
	)
	store.add("Item Tax Template", "VAT 7.5", custom_vat_category="S")
	store.add("Item Tax Template", "Exempt", custom_vat_category="E")
	return NgProfile()


def line(code, qty, rate, template="VAT 7.5", vat=7.5, hs="8471.30", **extra):
	amount = qty * rate
	return _dict(
		item_code=code,
		item_name=code,
		item_group="Products",
		description=f"<p>{code}</p>",
		qty=qty,
		uom="Nos",
		rate=rate,
		amount=amount,
		net_rate=rate,
		net_amount=amount,
		item_tax_template=template,
		item_tax_rate=json.dumps({"VAT - ZN": vat}),
		custom_hs_code_=hs,
		**extra,
	)


def invoice(items=None, name="ACC-SINV-2026-00001", **fields):
	values = dict(
		doctype=SI,
		name=name,
		company="Zinye NG",
		company_address="ZN-Office",
		customer="Buyer Ltd",
		customer_address="BL-Office",
		posting_date="2026-12-01",
		posting_time="9:05:01.250000",
		due_date="2026-12-31",
		currency="NGN",
		is_return=0,
		items=items if items is not None else [line("LAPTOP", 2, 500000.0), line("BAG", 1, 15000.0)],
		taxes=[_dict(charge_type="On Net Total", account_head="VAT - ZN", rate=7.5)],
		rounding_adjustment=0,
		disable_rounded_total=1,
		grand_total=1091125.0,
		outstanding_amount=1091125.0,
		custom_einvoice_attempts=1,
	)
	values.update(fields)
	doc = Doc(**values)
	store.docs[(SI, name)] = doc
	return doc


# ---------------------------------------------------------------- IRN
def test_irn_format():
	assert build_irn("ACC-SINV-2026-00001", "94nd90nr", "2026-12-01") == "ACCSINV202600001-94ND90NR-20261201"
	assert is_valid_irn("INV001-94ND90NR-20240611")
	assert not is_valid_irn("INV-001-94ND90NR-20240611")


@pytest.mark.parametrize("service_id", ["", "SHORT", "TOO-LONG1", "12345678X"])
def test_irn_rejects_a_bad_service_id(service_id):
	with pytest.raises(IrnError):
		build_irn("INV1", service_id, "2026-12-01")


def test_irn_accepts_date_objects():
	import datetime

	assert build_irn("INV1", "ABCD1234", datetime.date(2026, 1, 9)).endswith("-20260109")


# ---------------------------------------------------------------- QR
@pytest.mark.parametrize("key_form", [1, 2])
def test_qr_payload_decrypts_to_irn_timestamp_and_certificate(rsa_keys, key_form):
	private, pem, b64_pem = rsa_keys
	payload = encrypt_qr_payload(
		"INV1-ABCD1234-20261201", "CERT123", (pem, b64_pem)[key_form - 1], 1764590000
	)
	assert decrypt(private, payload) == {"irn": "INV1-ABCD1234-20261201.1764590000", "certificate": "CERT123"}


def test_qr_needs_key_and_certificate(rsa_keys):
	with pytest.raises(QrError):
		encrypt_qr_payload("I-ABCD1234-20261201", "CERT", "not a key")
	with pytest.raises(QrError):
		qr_plaintext("I-ABCD1234-20261201", "")


# ---------------------------------------------------------------- payload
def test_payload_for_a_b2b_invoice(ng):
	doc = invoice(
		items=[line("LAPTOP", 2, 500000.0), line("BAG", 1, 15000.0), line("BOOK", 3, 2000.0, "Exempt", 0)]
	)
	body = build_invoice(doc, ng, "ACCSINV202600001-ABCD1234-20261201", "biz-1")

	assert body["irn"] == "ACCSINV202600001-ABCD1234-20261201"
	assert body["business_id"] == "biz-1"
	assert body["invoice_kind"] == "B2B"
	assert body["invoice_type_code"] == "381"  # NRS: 381 = commercial invoice
	assert body["issue_date"] == body["tax_point_date"] == "2026-12-01"
	assert body["issue_time"] == "09:05:01"
	assert body["document_currency_code"] == body["tax_currency_code"] == "NGN"
	assert body["payment_status"] == "PENDING"
	assert "billing_reference" not in body  # empty fields are left out

	supplier = body["accounting_supplier_party"]
	assert supplier["tin"] == "12345678-0001"
	assert supplier["telephone"] == "+2348031234567"
	assert supplier["postal_address"] == {
		"street_name": "1 Allen Avenue",
		"city_name": "Ikeja",
		"postal_zone": "100001",
		"lga": "NG-LA-IKJ",
		"state": "NG-LA",
		"country": "NG",
	}
	assert body["accounting_customer_party"]["postal_address"]["state"] == "NG-FC"
	assert body["accounting_customer_party"]["tin"] == "87654321-0001"

	tax = body["tax_total"][0]
	assert tax["tax_amount"] == 76125.0  # 7.5 % of 1,015,000
	assert tax["tax_subtotal"] == [
		{
			"taxable_amount": 1015000.0,
			"tax_amount": 76125.0,
			"tax_category": {"id": "STANDARD_VAT", "percent": 7.5},
		},
		{"taxable_amount": 6000.0, "tax_amount": 0.0, "tax_category": {"id": "EXEMPTED", "percent": 0.0}},
	]
	assert body["legal_monetary_total"] == {
		"line_extension_amount": 1021000.0,
		"tax_exclusive_amount": 1021000.0,
		"tax_inclusive_amount": 1097125.0,
		"payable_amount": 1097125.0,
	}
	first = body["invoice_line"][0]
	assert first["hsn_code"] == "8471.30"
	assert first["invoiced_quantity"] == 2.0
	assert first["line_extension_amount"] == 1000000.0
	assert first["item"] == {
		"name": "LAPTOP",
		"description": "LAPTOP",
		"sellers_item_identification": "LAPTOP",
	}
	assert first["price"] == {"price_amount": 500000.0, "base_quantity": 1, "price_unit": "EA"}
	assert "isic_code" not in first and first["product_category"] == "Products"
	assert "lga" not in body["accounting_customer_party"]["postal_address"]  # no LGA code on that address


def test_service_lines_carry_an_isic_code_from_the_item(ng):
	store.add("Item", "CONSULTING", custom_sac_code="6202")
	doc = invoice(items=[line("CONSULTING", 1, 100000.0, hs=None)])
	first = build_invoice(doc, ng, "I-ABCD1234-20261201", "biz")["invoice_line"][0]
	assert first["isic_code"] == "6202" and first["service_category"] == "Products"
	assert "hsn_code" not in first and "product_category" not in first


def test_payload_for_a_credit_note_points_at_the_original_irn(ng):
	invoice(name="ACC-SINV-2026-00001", custom_nrs_irn="ACCSINV202600001-ABCD1234-20261201")
	note = invoice(
		items=[line("BAG", -1, 15000.0)],
		name="ACC-SINV-2026-00002",
		is_return=1,
		return_against="ACC-SINV-2026-00001",
		rounding_adjustment=-0.25,
		disable_rounded_total=0,
	)
	body = build_invoice(note, ng, "ACCSINV202600002-ABCD1234-20261202", "biz")
	assert body["invoice_type_code"] == "380"  # NRS: 380 = credit note
	assert body["billing_reference"] == [
		{"irn": "ACCSINV202600001-ABCD1234-20261201", "issue_date": "2026-12-01"}
	]
	assert "due_date" not in body
	assert body["invoice_line"][0]["invoiced_quantity"] == 1.0
	assert body["legal_monetary_total"]["tax_inclusive_amount"] == 16125.0
	assert body["legal_monetary_total"]["payable_amount"] == 16125.25  # |-16125 - 0.25|


def test_credit_note_needs_the_original_sent_first(ng):
	invoice(name="ACC-SINV-2026-00001")
	note = invoice(name="ACC-SINV-2026-00002", is_return=1, return_against="ACC-SINV-2026-00001")
	with pytest.raises(ValidationError):
		build_invoice(note, ng, "I-ABCD1234-20261201", "biz")


def test_debit_note_type_code(ng):
	invoice(name="ACC-SINV-2026-00001", custom_nrs_irn="ACCSINV202600001-ABCD1234-20261201")
	doc = invoice(name="ACC-SINV-2026-00003", is_debit_note=1, return_against="ACC-SINV-2026-00001")
	assert build_invoice(doc, ng, "I-ABCD1234-20261201", "biz")["invoice_type_code"] == "384"


def test_foreign_currency_invoice_keeps_ngn_as_tax_currency(ng):
	body = build_invoice(invoice(currency="USD"), ng, "I-ABCD1234-20261201", "biz")
	assert body["document_currency_code"] == "USD"
	assert body["tax_currency_code"] == "NGN"


def test_paid_invoice(ng):
	assert (
		build_invoice(invoice(outstanding_amount=0), ng, "I-ABCD1234-20261201", "biz")["payment_status"]
		== "PAID"
	)


def test_b2c_customer_without_tin(ng):
	doc = invoice(customer="Walk-in", customer_address=None)
	body = build_invoice(doc, ng, "I-ABCD1234-20261201", "biz")
	assert body["invoice_kind"] == "B2C"
	assert "accounting_customer_party" not in body
	ng.validate_document(doc)  # no TIN needed for B2C
	assert not ng.requires_party_address(doc)
	assert ng.requires_party_address(invoice())


@pytest.mark.parametrize(
	"value,expected",
	[
		("0803 123 4567", "+2348031234567"),
		("2348031234567", "+2348031234567"),
		("+44 20 1234", "+44201234"),
		("803 123", None),
		("", None),
	],
)
def test_phone(value, expected):
	assert phone(value) == expected


def test_time_of_day():
	import datetime

	assert time_of_day(datetime.timedelta(hours=17, minutes=59, seconds=4)) == "17:59:04"
	assert time_of_day("7:05") == "07:05:00"
	assert time_of_day(None) is None


# ---------------------------------------------------------------- profile rules
def test_buyer_identifier(ng):
	assert ng.buyer_tin("87654321-0001", "RC 1") == "87654321-0001"
	assert ng.buyer_tin("", "RC 1234567") == "RC-1234567"
	assert ng.buyer_tin(None, "1234567") == "RC-1234567"
	assert ng.buyer_tin(None, None) is None


def test_customer_with_only_an_rc_number_is_fine(ng):
	doc = invoice(customer="No TIN Ltd")
	ng.validate_document(doc)
	assert (
		build_invoice(doc, ng, "I-ABCD1234-20261201", "biz")["accounting_customer_party"]["tin"]
		== "RC-1234567"
	)


def test_validate_lists_every_missing_piece(ng):
	store.docs[("Company", "Zinye NG")].tax_id = ""
	store.add("Customer", "Anon", customer_name="Anon")
	doc = invoice(customer="Anon", items=[line("WIDGET", 1, 10.0, hs=None)])
	with pytest.raises(ValidationError) as err:
		ng.validate_document(doc)
	message = str(err.value)
	assert "Zinye NG" in message and "Anon" in message and "WIDGET" in message


def test_buyer_and_seller_need_an_email(ng):
	store.docs[("Company", "Zinye NG")].email = None
	store.add("Customer", "Silent Ltd", customer_name="Silent Ltd", tax_id="11112222-0001")
	with pytest.raises(ValidationError) as err:
		ng.validate_document(invoice(customer="Silent Ltd"))
	assert "Company Zinye NG needs an email" in str(err.value)
	assert "Customer Silent Ltd needs an email" in str(err.value)
	store.docs[("Address", "ZN-Office")].email_id = "office@zinye.test"
	store.docs[("Address", "BL-Office")].email_id = "office@silent.test"
	ng.validate_document(invoice(customer="Silent Ltd"))


def test_lga_is_sent_only_as_an_nrs_code():
	from zinye_einvoice.countries.ng.nrs.payload import lga_code

	assert lga_code("ng-la-ikj") == "NG-LA-IKJ"
	assert lga_code("Ikeja") is None


def test_no_out_of_scope_category(ng):
	with pytest.raises(ValidationError):
		ng.tax_category_code("O")


def test_purchase_invoices_are_not_validated(ng):
	ng.validate_document(_dict(doctype="Purchase Invoice", company="Nobody"))


def test_nigerian_addresses_need_a_state(ng):
	assert ng.resolve_address_codes(_dict(name="A", country="Nigeria", state="Abuja")) == ("NG", "FC")
	with pytest.raises(ValidationError):
		ng.resolve_address_codes(_dict(name="A", country="Nigeria", state="Lagoss"))


def test_explicit_invoice_kind_wins(ng):
	assert ng.invoice_kind(_dict(customer="Walk-in", custom_nrs_invoice_kind="B2G")) == "B2G"


# ---------------------------------------------------------------- adapters
class FakeResponse:
	def __init__(self, status_code, body=None):
		self.status_code = status_code
		self.body = body if body is not None else {}

	@property
	def ok(self):
		return self.status_code < 400

	def json(self):
		return self.body

	@property
	def text(self):
		return json.dumps(self.body)


class FakeSettings(_dict):
	def get_password(self, fieldname, raise_exception=True):
		return self.get(fieldname)

	def db_set(self, fieldname, value):
		self[fieldname] = value


@pytest.fixture
def api(ng, rsa_keys, monkeypatch):
	"""An NRS MBS adapter whose HTTP calls are answered from ``api.replies``
	(path suffix -> list of FakeResponse) and recorded in ``api.calls``."""
	private, _pem, b64_pem = rsa_keys
	settings = FakeSettings(
		name="NG-MBS",
		doctype="E-Invoice Settings",
		custom_environment="Production",
		base_url="https://mbs.test/",
		api_key="key",
		api_secret="secret",
		custom_nrs_business_id="biz-1",
		custom_nrs_service_id="ABCD1234",
		custom_nrs_public_key=b64_pem,
		custom_nrs_certificate="CERT123",
	)
	adapter = NrsMbsAdapter(settings, ng)
	adapter.calls, adapter.replies, adapter.saved = [], {}, []
	adapter.private_key = private
	adapter.save_outgoing_payload = lambda doc, payload: adapter.saved.append(payload)

	def request(method, url, headers=None, timeout=None, **kwargs):
		adapter.calls.append((method, url, headers, kwargs.get("json")))
		for suffix, replies in adapter.replies.items():
			if url.endswith(suffix) or suffix in url:
				return replies.pop(0)
		raise AssertionError(f"unexpected call {method} {url}")

	monkeypatch.setattr(client.requests, "request", request)
	return adapter


def paths(adapter):
	return [(m, url.replace("https://mbs.test", "")) for m, url, *_ in adapter.calls]


def test_send_validates_then_signs_and_stores_irn_and_qr(api):
	api.replies = {
		"/validate": [FakeResponse(200)],
		"/sign": [FakeResponse(201, {"code": 201})],
		"/transmit/": [FakeResponse(200)],
	}
	doc = invoice()
	status, body = api.submit_invoice(SI, doc)

	irn = "ACCSINV202600001-ABCD1234-20261201"
	assert (status, body["irn"]) == (201, irn)
	assert paths(api) == [
		("POST", "/api/v1/invoice/validate"),
		("POST", "/api/v1/invoice/sign"),
		("POST", f"/api/v1/invoice/transmit/{irn}"),  # NRS forwards it to the buyer
	]
	assert doc.custom_nrs_transmitted == 1
	_method, _url, headers, sent = api.calls[1]
	assert headers["x-api-key"] == "key" and headers["x-api-secret"] == "secret"
	assert sent["irn"] == irn and api.saved == [sent]
	assert store.docs[(SI, doc.name)].custom_nrs_irn == irn
	qr = decrypt(api.private_key, doc.custom_nrs_qr_data)
	assert qr["irn"].startswith(irn + ".") and qr["certificate"] == "CERT123"
	assert api.parse_submit_response(status, body) == {
		"document_id": irn,
		"reporting_status": "reported",
		"exchange_status": None,
		"success": True,
	}


def test_a_validation_error_is_returned_without_signing(api):
	api.replies = {"/validate": [FakeResponse(400, {"message": "hsn_code missing"})]}
	status, body = api.submit_invoice(SI, invoice())
	assert status == 400 and body["step"] == "validate"
	assert paths(api) == [("POST", "/api/v1/invoice/validate")]
	assert not api.parse_submit_response(status, body)["success"]


def test_a_retry_does_not_send_again_when_nrs_already_has_the_irn(api):
	api.replies = {"/confirm/": [FakeResponse(200, {"data": {"status": "Valid"}})]}
	doc = invoice(
		custom_nrs_irn="ACCSINV202600001-ABCD1234-20261201",
		custom_einvoice_attempts=2,
		custom_nrs_transmitted=1,
	)
	status, body = api.submit_invoice(SI, doc)
	assert status == 200 and body["already_signed"]
	assert paths(api) == [("GET", "/api/v1/invoice/confirm/ACCSINV202600001-ABCD1234-20261201")]
	assert doc.custom_nrs_qr_data
	assert api.parse_submit_response(status, body)["success"]


def test_a_retry_sends_when_nrs_does_not_have_the_irn(api):
	api.replies = {
		"/confirm/": [FakeResponse(404)],
		"/validate": [FakeResponse(200)],
		"/sign": [FakeResponse(201)],
		"/transmit/": [FakeResponse(200)],
	}
	doc = invoice(custom_nrs_irn="ACCSINV202600001-ABCD1234-20261201")
	status, _body = api.submit_invoice(SI, doc)
	assert status == 201
	assert [p for _m, p in paths(api)][1:3] == ["/api/v1/invoice/validate", "/api/v1/invoice/sign"]


def test_a_retry_passes_on_a_server_error_from_confirm(api):
	api.replies = {"/confirm/": [FakeResponse(503)]}
	status, body = api.submit_invoice(SI, invoice(custom_nrs_irn="ACCSINV202600001-ABCD1234-20261201"))
	assert status == 503 and body["step"] == "confirm"  # core/send.py retries a 5xx


def test_duplicate_irn_on_sign_counts_as_signed(api):
	api.replies = {
		"/validate": [FakeResponse(200)],
		"/sign": [FakeResponse(409, {"message": "duplicate irn"})],
		"/confirm/": [FakeResponse(200, {"status": "signed"})],
	}
	status, body = api.submit_invoice(SI, invoice())
	assert status == 200 and body["already_signed"]


def test_missing_nrs_settings_are_named(api):
	api.settings.custom_nrs_service_id = ""
	api.settings.custom_nrs_certificate = None
	with pytest.raises(ValidationError) as err:
		api.submit_invoice(SI, invoice())
	assert "NRS Service ID" in str(err.value) and "NRS Certificate" in str(err.value)
	assert api.calls == []


def test_purchase_invoices_are_not_sent(api):
	with pytest.raises(ValidationError):
		api.submit_invoice("Purchase Invoice", invoice())


def test_status_from_confirm(api):
	assert api.get_status_from_document_status({"data": {"status": "Valid"}}) == "reported"
	assert api.get_status_from_document_status({"invoice_status": "Invalid"}) == "rejected"
	assert api.get_status_from_document_status({"status": "success"}) is None
	confirm = {
		"code": 200,
		"data": {"issue_date": "2026-12-01", "payment_status": "PENDING", "delivered": True},
	}
	assert api.get_status_from_document_status(confirm) == "reported"


def test_mbs_needs_key_and_secret(api):
	api.settings.api_secret = None
	with pytest.raises(ValidationError):
		api.get_auth_headers()


@pytest.mark.parametrize(
	"status, body, ok",
	[
		(404, {"message": "invoice not found"}, True),
		(400, {"message": "irn not found"}, True),
		(200, {"data": {}}, True),
		(400, {"error": {"public_message": "unable to validate api key"}}, False),  # NRS bad key
		(200, "<html>NRS Merchant Buyer Solution</html>", False),  # the portal host
		(404, {"code": 404, "message": "No route found for this path."}, False),  # api.firsmbs.com
		(401, {"message": "x"}, False),
		(403, {"message": "x"}, False),
		(503, {"message": "x"}, False),
	],
)
def test_test_auth_checks_only_the_keys(api, status, body, ok):
	api.replies = {"/confirm/": [FakeResponse(status, body)]}
	result = api.verify_auth()
	assert result["status"] == ("success" if ok else "error")
	assert paths(api) == [("GET", "/api/v1/invoice/confirm/AUTHCHECK-ABCD1234-19700101")]
	assert api.settings.last_test_status == ("Passed" if ok else "Failed")


def test_country_fixture_is_consistent():
	import os

	import zinye_einvoice.countries.ng as ng_pkg

	path = os.path.join(os.path.dirname(ng_pkg.__file__), "fixtures", "custom_field.json")
	entries = json.load(open(path))
	for entry in entries:
		assert entry["name"] == f"{entry['dt']}-{entry['fieldname']}"
		assert entry["module"] == "E-Invoice"
	fieldnames = {e["fieldname"] for e in entries}
	assert {
		"custom_nrs_irn",
		"custom_nrs_qr_data",
		"custom_nrs_service_id",
		"custom_lga",
		"custom_rc_number",
	} <= fieldnames


# ---------------------------------------------------------------- settings form
def test_nrs_provider_fills_auth_type_and_sandbox_url(monkeypatch):
	from zinye_einvoice.core import registry

	monkeypatch.setattr(registry, "country_code_of", lambda company: "NG")
	monkeypatch.setattr(
		registry,
		"_providers",
		lambda: {
			"NG": {"NRS MBS (direct)": "zinye_einvoice.countries.ng.providers.nrs_mbs.adapter.NrsMbsAdapter"}
		},
	)
	monkeypatch.setattr(registry.frappe, "get_attr", lambda path: NrsMbsAdapter, raising=False)

	assert registry.get_provider_defaults("Zinye", "NRS MBS (direct)", "Sandbox") == {
		"auth_type": "api_key",
		"base_url": "https://sandbox.einvoice.nrs.gov.ng",
		"production_base_url": "https://einvoice1.nrs.gov.ng",
		"sandbox_base_url": "https://sandbox.einvoice.nrs.gov.ng",
		"requires_ip_whitelist": True,
		"uses_webhooks": False,
	}
	assert registry.get_provider_defaults("Zinye", "NRS MBS (direct)", "Production")["base_url"] == "https://einvoice1.nrs.gov.ng"
	assert registry.get_provider_defaults("Zinye", "Unknown", "Sandbox") == {}


def test_nigeria_labels_say_tin_and_hide_peppol(ng):
	labels = ng.ui_labels()
	assert labels["tax_id_label"] == "TIN" and labels["uses_peppol"] is False


def test_pasting_the_whole_crypto_keys_file_splits_it():
	settings = FakeSettings(
		custom_nrs_public_key='{\n "public_key": "TFMwdExT", "certificate": "CERT123"\n}',
		custom_nrs_certificate=None,
	)
	NrsMbsAdapter.prepare_settings(settings)
	assert settings.custom_nrs_public_key == "TFMwdExT"
	assert settings.custom_nrs_certificate == "CERT123"


def test_a_plain_public_key_is_left_alone():
	settings = FakeSettings(custom_nrs_public_key="TFMwdExT", custom_nrs_certificate="OLD")
	NrsMbsAdapter.prepare_settings(settings)
	assert (settings.custom_nrs_public_key, settings.custom_nrs_certificate) == ("TFMwdExT", "OLD")


# ---------------------------------------------------------------- VAT only, at 7.5 %
def test_withholding_and_stamp_duty_rows_are_not_vat(ng):
	items = [line("LAPTOP", 2, 500000.0), line("BAG", 1, 15000.0)]
	for item in items:
		item.item_tax_rate = json.dumps({"VAT - ZN": 7.5, "WHT Payable - ZN": 5})
	doc = invoice(
		items=items,
		taxes=[
			_dict(charge_type="On Net Total", account_head="VAT - ZN", rate=7.5),
			_dict(charge_type="On Net Total", account_head="WHT Payable - ZN", rate=5),
			_dict(charge_type="Actual", account_head="Stamp Duty - ZN", rate=0, tax_amount=50),
		],
	)
	body = build_invoice(doc, ng, "ACCSINV202600001-ABCD1234-20261201", "biz-1")
	assert body["tax_total"][0]["tax_amount"] == 76125.0
	assert body["tax_total"][0]["tax_subtotal"][0]["tax_category"]["percent"] == 7.5


def test_vat_rate_comes_from_vat_rows_when_lines_have_no_item_rates(ng):
	items = [line("LAPTOP", 2, 500000.0, template=None)]
	items[0].item_tax_rate = None
	doc = invoice(
		items=items,
		taxes=[
			_dict(charge_type="On Net Total", account_head="Withholding Tax - ZN", rate=10),
			_dict(charge_type="On Net Total", account_head="VAT - ZN", rate=7.5),
		],
	)
	body = build_invoice(doc, ng, "ACCSINV202600001-ABCD1234-20261201", "biz-1")
	assert body["tax_total"][0]["tax_amount"] == 75000.0


@pytest.mark.parametrize(
	"text, is_vat",
	[
		("VAT - ZT", True),
		("Output VAT 7.5% - ZN", True),
		("Value Added Tax - ZN", True),
		("WHT Payable - ZN", False),
		("Stamp Duty - ZN", False),
		("Private Equity - ZN", False),  # "vat" inside a word is not VAT
	],
)
def test_vat_account_names(text, is_vat):
	from zinye_einvoice.countries.ng.nrs.vat import is_vat_text

	assert is_vat_text(text) is is_vat


def test_an_invoice_at_5_percent_vat_is_refused(ng):
	doc = invoice(items=[line("LAPTOP", 2, 500000.0, vat=5)])
	with pytest.raises(ValidationError, match=r"7\.5%"):
		ng.validate_document(doc)


def test_a_standard_line_with_no_vat_row_is_refused(ng):
	items = [line("LAPTOP", 2, 500000.0, template=None)]
	items[0].item_tax_rate = None
	doc = invoice(items=items, taxes=[])
	with pytest.raises(ValidationError, match="LAPTOP \\(0%\\)"):
		ng.validate_document(doc)


def test_exempt_lines_need_no_vat(ng):
	doc = invoice(items=[line("BOOK", 3, 2000.0, "Exempt", 0)], taxes=[])
	ng.validate_document(doc)  # no error


# ---------------------------------------------------------------- print format
def test_print_format_is_jinja_with_irn_and_qr():
	import jinja2

	from zinye_einvoice.countries.ng import print_format

	jinja2.Environment().parse(print_format.HTML)  # valid Jinja
	assert "custom_nrs_irn" in print_format.HTML
	assert "nrs_qr_image(doc)" in print_format.HTML
	assert "Not yet signed by NRS" in print_format.HTML


def test_print_format_is_installed_with_the_country(monkeypatch):
	from zinye_einvoice.countries.ng import print_format

	calls = []
	monkeypatch.setattr(print_format, "install", lambda: calls.append(1))
	NgProfile().install()
	assert calls == [1]


# ---------------------------------------------------------------- transmit, payment status
def test_a_failed_transmit_keeps_the_invoice_cleared(api):
	api.replies = {
		"/validate": [FakeResponse(200)],
		"/sign": [FakeResponse(201)],
		"/transmit/": [FakeResponse(502, {"message": "buyer not reachable"})],
	}
	doc = invoice()
	status, body = api.submit_invoice(SI, doc)
	assert status == 201 and api.parse_submit_response(status, body)["success"]
	assert not doc.get("custom_nrs_transmitted")


def test_payment_status_update_body(api):
	api.replies = {"/update/": [FakeResponse(200)]}
	assert api.update_payment_status("IRN-1", "PARTIAL", reference="SINV-1", amount=5000)[0] == 200
	method, url, _headers, sent = api.calls[0]
	assert (method, url) == ("PATCH", "https://mbs.test/api/v1/invoice/update/IRN-1")
	assert sent == {"payment_status": "PARTIAL", "reference": "SINV-1", "amount": 5000.0}

	api.replies = {"/update/": [FakeResponse(200)]}
	api.update_payment_status("IRN-1", "PAID", reference="SINV-1", amount=10750)
	assert api.calls[1][3] == {"payment_status": "PAID", "reference": "SINV-1"}

	for refused in ("HALF", "PENDING"):  # NRS refuses PENDING on update
		with pytest.raises(ValidationError):
			api.update_payment_status("IRN-1", refused)


@pytest.mark.parametrize(
	"total, outstanding, expected",
	[
		(10750, 10750, ("PENDING", 0.0)),
		(10750, 0, ("PAID", 10750.0)),
		(10750, 750, ("PARTIAL", 10000.0)),
		(-10750, -10750, ("PENDING", 0.0)),  # a credit note nobody has refunded
		(-10750, 0, ("PAID", 10750.0)),
	],
)
def test_payment_status_from_outstanding(total, outstanding, expected):
	from zinye_einvoice.countries.ng.nrs.payments import status_for

	assert status_for(total, outstanding) == expected


def test_transmit_refused_for_the_key_is_not_an_error(api, monkeypatch):
	# Sandbox, 3 Dec 2026: a self-integrating taxpayer's MBS keys get 403 on /transmit.
	logged = []
	monkeypatch.setattr(frappe, "log_error", lambda *a, **k: logged.append(a), raising=False)
	api.replies = {"/transmit/": [FakeResponse(403, {"error": {"public_message": "access denied"}})]}
	ok, message = api.transmit(invoice(), "IRN-1")
	assert not ok and "403" in message and logged == []


# ---------------------------------------------------------------- point of sale
@pytest.mark.parametrize(
	"customer, fields, kind",
	[
		("No TIN Ltd", {"is_pos": 1}, "B2B"),  # has a CAC number: still B2B
		("Buyer Ltd", {"is_pos": 1}, "B2B"),  # has a TIN
		("Cash Buyer", {"is_pos": 1}, "B2C"),
		("Cash Buyer", {"is_consolidated": 1}, "B2C"),  # made at POS closing
		("Cash Buyer", {}, "B2B"),  # an ordinary invoice is not guessed to be B2C
		("Cash Buyer", {"is_pos": 1, "custom_nrs_invoice_kind": "B2G"}, "B2G"),
	],
)
def test_pos_sales_without_a_buyer_tin_are_b2c(ng, customer, fields, kind):
	store.add("Customer", "Cash Buyer", customer_name="Cash Buyer")
	assert ng.invoice_kind(invoice(customer=customer, **fields)) == kind


def test_a_pos_sale_is_sent_paid_and_without_a_buyer(ng):
	store.add("Customer", "Cash Buyer", customer_name="Cash Buyer")
	doc = invoice(customer="Cash Buyer", customer_address=None, is_pos=1, outstanding_amount=0)
	ng.validate_document(doc)  # no buyer TIN or email needed
	body = build_invoice(doc, ng, "ACCSINV202600001-ABCD1234-20261201", "biz-1")
	assert body["invoice_kind"] == "B2C"
	assert "accounting_customer_party" not in body
	assert body["payment_status"] == "PAID"


def test_a_paid_pos_sale_records_paid_after_signing(api, monkeypatch):
	"""A sale paid at the till is signed as PAID; the form shows that at once."""

	class Meta:
		def has_field(self, fieldname):
			return fieldname == "custom_nrs_payment_status"

	monkeypatch.setattr(frappe, "get_meta", lambda doctype: Meta())
	api.replies = {
		"/validate": [FakeResponse(200)],
		"/sign": [FakeResponse(201)],
		"/transmit/": [FakeResponse(403)],
	}
	doc = invoice(is_pos=1, outstanding_amount=0)
	assert api.submit_invoice(SI, doc)[0] == 201
	assert api.saved[0]["payment_status"] == "PAID"
	assert store.docs[(SI, doc.name)].custom_nrs_payment_status == "PAID"


def test_payment_status_is_not_recorded_without_the_field(api):
	api.replies = {
		"/validate": [FakeResponse(200)],
		"/sign": [FakeResponse(201)],
		"/transmit/": [FakeResponse(200)],
	}
	doc = invoice()
	assert api.submit_invoice(SI, doc)[0] == 201
	assert not doc.get("custom_nrs_payment_status")
