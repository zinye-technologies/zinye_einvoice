import pytest

from einvoice_erpgulf.countries.ae.profile import AeProfile, tin_from_trn
from einvoice_erpgulf.countries.be.profile import BeProfile
from einvoice_erpgulf.countries.om.profile import OmProfile
from tests.fake_frappe import ValidationError, _dict


def test_ae_endpoint_is_first_ten_digits_of_trn():
	assert tin_from_trn("100-1234-5678-9003") == "1001234567"
	assert AeProfile().endpoint_id_from_tax_id("100123456789003") == "1001234567"


def test_be_endpoint_from_vat_number():
	be = BeProfile()
	assert be.endpoint_id_from_tax_id("BE0123456789") == "0123456789"
	assert be.endpoint_id_from_tax_id("0123.456.789") == "0123456789"
	assert be.endpoint_id_from_tax_id("123456789") == "0123456789"  # leading zero restored


def test_endpoint_parsing_keeps_explicit_scheme():
	be = BeProfile()
	assert be.endpoint("0208:0123456789") == ("0123456789", "0208")
	assert be.endpoint("0123456789") == ("0123456789", "0208")


def test_tax_category_code():
	ae = AeProfile()
	assert ae.tax_category_code("S - Standard rated") == "S"
	assert ae.tax_category_code("reverse charge") == "AE"
	assert ae.tax_category_code("N - Margin scheme") == "N"
	with pytest.raises(ValidationError):
		BeProfile().tax_category_code("N - Margin scheme")  # not an EN 16931 category


def test_customization_ids():
	assert AeProfile().process_billing["customization_id"] == "urn:peppol:pint:billing-1@ae-1"
	assert OmProfile().process_self_billing["customization_id"] == "urn:peppol:pint:selfbilling-1@om-1"
	assert BeProfile().process_billing["profile_id"] == "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"


def test_ae_region_is_required_for_domestic_addresses():
	ae = AeProfile()
	assert ae.resolve_address_codes(_dict(name="A1", country="United Arab Emirates", emirate="Dubai")) == (
		"AE",
		"DXB",
	)
	with pytest.raises(ValidationError):
		ae.resolve_address_codes(_dict(name="A2", country="United Arab Emirates", emirate=None))


def test_be_requires_buyer_or_order_reference():
	be = BeProfile()
	be.validate_document(_dict(name="INV-1", po_no="PO-7"))
	be.validate_document(_dict(name="INV-2", custom_buyer_reference="REF-1"))
	with pytest.raises(ValidationError):
		be.validate_document(_dict(name="INV-3"))
