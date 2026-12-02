"""UBL 2.1 builder: amounts must match what ERPNext computed for the invoice.

The invoice fixtures mirror ERPNext's own arithmetic: ``amount`` is qty x rate,
``net_amount`` is the line after any document discount has been spread over
the lines (ERPNext does this in taxes_and_totals.apply_discount_amount), and
``total_taxes_and_charges`` / ``grand_total`` are the document totals.
"""

import xml.etree.ElementTree as ET

import pytest

from einvoice_erpgulf.core.standards.ubl.builder import build_ubl, party_from_company, party_from_customer
from einvoice_erpgulf.countries.ae.profile import AeProfile
from einvoice_erpgulf.countries.be.profile import BeProfile
from tests.fake_frappe import Doc, _dict, store

NS = {
	"inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
	"cn": "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2",
	"cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
	"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}


# ---------------------------------------------------------------- fixtures
@pytest.fixture
def be_parties():
	store.add("Company", "Zinye BE", company_name="Zinye BE", tax_id="BE0123456789", email="ar@zinye.test")
	store.add(
		"Address", "ZB-Billing", address_line1="Rue 1", city="Brussels", pincode="1000", country="Belgium"
	)
	store.add("Customer", "Buyer BV", customer_name="Buyer BV", tax_id="BE0987654321")
	store.add(
		"Address", "BB-Billing", address_line1="Straat 2", city="Gent", pincode="9000", country="Belgium"
	)
	store.add(
		"Bank Account",
		"ZB-Bank",
		company="Zinye BE",
		is_company_account=1,
		disabled=0,
		iban="BE71 0961 2345 6769",
		bank_account_no=None,
	)
	profile = BeProfile()
	supplier = party_from_company("Zinye BE", profile, "ZB-Billing")
	customer = party_from_customer("Buyer BV", profile, "BB-Billing")
	return profile, supplier, customer


def line(item_code, qty, rate, net_amount=None, tax_rate=None, category=None):
	amount = qty * rate
	net_amount = amount if net_amount is None else net_amount
	item = _dict(
		item_code=item_code,
		item_name=item_code,
		description=item_code,
		qty=qty,
		uom="Nos",
		rate=rate,
		amount=amount,
		net_rate=net_amount / qty,
		net_amount=net_amount,
	)
	if tax_rate is not None:
		template = f"VAT {tax_rate} {category or 'S'}"
		store.add("Item Tax Template", template, custom_vat_category=category or "S")
		item.item_tax_template = template
		item.item_tax_rate = f'{{"VAT - ZB": {tax_rate}}}'
	return item


def invoice(items, taxes_rate=21.0, **fields):
	doc = Doc(
		doctype="Sales Invoice",
		name="ACC-SINV-0001",
		company="Zinye BE",
		customer="Buyer BV",
		posting_date="2026-12-01",
		due_date="2026-12-31",
		currency="EUR",
		conversion_rate=1.0,
		po_no="PO-1",
		is_return=0,
		items=items,
		taxes=[_dict(charge_type="On Net Total", rate=taxes_rate)],
		discount_amount=0,
		rounding_adjustment=0,
		disable_rounded_total=1,
	)
	doc.update(fields)
	return doc


def parse(xml_bytes):
	return ET.fromstring(xml_bytes)


def amount(root, path):
	el = root.find(path, NS)
	assert el is not None, f"{path} missing"
	return el.text


def amounts(root, path):
	return [el.text for el in root.findall(path, NS)]


# ---------------------------------------------------------------- tests
def test_simple_invoice_totals(be_parties):
	profile, supplier, customer = be_parties
	doc = invoice([line("A", 2, 50.0), line("B", 1, 100.0)])
	root = parse(build_ubl(doc, profile, supplier, customer))

	assert root.tag == f"{{{NS['inv']}}}Invoice"
	assert amount(root, "cbc:DocumentCurrencyCode") == "EUR"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:LineExtensionAmount") == "200.00"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount") == "200.00"
	assert amount(root, "cac:TaxTotal/cbc:TaxAmount") == "42.00"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount") == "242.00"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "242.00"
	assert amount(root, "cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID") == "BE71096123456769"
	assert amount(root, "cac:AccountingSupplierParty/cac:Party/cbc:EndpointID") == "0123456789"


def test_document_discount_is_not_counted_twice(be_parties):
	"""ERPNext: 2 x 100 with a 20.00 additional discount on Net Total gives
	net_amount 90 per line, net total 180, VAT 21% = 37.80, grand total 217.80."""
	profile, supplier, customer = be_parties
	doc = invoice(
		[line("A", 1, 100.0, net_amount=90.0), line("B", 1, 100.0, net_amount=90.0)],
		discount_amount=20.0,
		apply_discount_on="Net Total",
		net_total=180.0,
		total_taxes_and_charges=37.80,
		grand_total=217.80,
	)
	root = parse(build_ubl(doc, profile, supplier, customer))

	assert amount(root, "cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount") == "180.00"
	assert amount(root, "cac:TaxTotal/cbc:TaxAmount") == "37.80"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "217.80"
	# BR-CO-13: tax exclusive = sum of lines - allowances + charges
	lines = sum(float(a) for a in amounts(root, "cac:InvoiceLine/cbc:LineExtensionAmount"))
	allowances = sum(float(a) for a in amounts(root, "cac:AllowanceCharge/cbc:Amount"))
	assert round(lines - allowances, 2) == 180.00
	assert amount(root, "cac:LegalMonetaryTotal/cbc:LineExtensionAmount") == f"{lines:.2f}"


def test_discount_on_mixed_rates_lands_on_each_rate(be_parties):
	"""A 10% document discount on a 21% line and a 6% line reduces both
	taxable amounts, not just the first one."""
	profile, supplier, customer = be_parties
	doc = invoice(
		[line("A", 1, 100.0, net_amount=90.0, tax_rate=21), line("B", 1, 100.0, net_amount=90.0, tax_rate=6)],
		discount_amount=20.0,
		apply_discount_on="Net Total",
	)
	root = parse(build_ubl(doc, profile, supplier, customer))

	subtotals = {
		st.find("cac:TaxCategory/cbc:Percent", NS).text: (
			st.find("cbc:TaxableAmount", NS).text,
			st.find("cbc:TaxAmount", NS).text,
		)
		for st in root.findall("cac:TaxTotal/cac:TaxSubtotal", NS)
	}
	assert subtotals == {"21": ("90.00", "18.90"), "6": ("90.00", "5.40")}
	assert amount(root, "cac:TaxTotal/cbc:TaxAmount") == "24.30"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "204.30"


def test_tax_total_is_sum_of_rounded_subtotals(be_parties):
	"""BR-CO-14: invoice VAT total = sum of the subtotal VAT amounts as printed."""
	profile, supplier, customer = be_parties
	doc = invoice([line("A", 1, 0.05, tax_rate=21), line("B", 1, 0.05, tax_rate=6)])
	root = parse(build_ubl(doc, profile, supplier, customer))

	subtotal_sum = sum(float(a) for a in amounts(root, "cac:TaxTotal/cac:TaxSubtotal/cbc:TaxAmount"))
	assert amount(root, "cac:TaxTotal/cbc:TaxAmount") == f"{subtotal_sum:.2f}"


def test_foreign_currency_invoice_keeps_its_own_currency(be_parties):
	"""A USD invoice from a Belgian company: amounts are in USD, so the
	document currency must be USD, and the VAT total is also given in EUR
	(BT-6 tax currency, BT-111)."""
	profile, supplier, customer = be_parties
	doc = invoice([line("A", 1, 100.0)], currency="USD", conversion_rate=0.9)
	root = parse(build_ubl(doc, profile, supplier, customer))

	assert amount(root, "cbc:DocumentCurrencyCode") == "USD"
	assert amount(root, "cbc:TaxCurrencyCode") == "EUR"
	totals = root.findall("cac:TaxTotal", NS)
	assert [
		(t.find("cbc:TaxAmount", NS).get("currencyID"), t.find("cbc:TaxAmount", NS).text) for t in totals
	] == [
		("USD", "21.00"),
		("EUR", "18.90"),
	]
	# the tax-currency total has no subtotals (BR-53 / UBL rules)
	assert totals[1].find("cac:TaxSubtotal", NS) is None
	assert root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", NS).get("currencyID") == "USD"


def test_same_currency_has_no_tax_currency(be_parties):
	profile, supplier, customer = be_parties
	root = parse(build_ubl(invoice([line("A", 1, 10.0)]), profile, supplier, customer))
	assert root.find("cbc:TaxCurrencyCode", NS) is None
	assert len(root.findall("cac:TaxTotal", NS)) == 1


def test_buyer_reference_field_is_used(be_parties):
	"""BeProfile accepts custom_buyer_reference as the buyer reference, so the
	builder must write it; the PO number then goes to OrderReference."""
	profile, supplier, customer = be_parties
	doc = invoice([line("A", 1, 10.0)], custom_buyer_reference="DEPT-42", po_no="PO-9")
	root = parse(build_ubl(doc, profile, supplier, customer))
	assert amount(root, "cbc:BuyerReference") == "DEPT-42"
	assert amount(root, "cac:OrderReference/cbc:ID") == "PO-9"


def test_buyer_reference_only(be_parties):
	profile, supplier, customer = be_parties
	doc = invoice([line("A", 1, 10.0)], custom_buyer_reference="DEPT-42", po_no=None)
	root = parse(build_ubl(doc, profile, supplier, customer))
	assert amount(root, "cbc:BuyerReference") == "DEPT-42"
	assert root.find("cac:OrderReference", NS) is None


def test_po_number_only_stays_buyer_reference(be_parties):
	"""Unchanged behaviour: with only a PO number it is the buyer reference."""
	profile, supplier, customer = be_parties
	root = parse(build_ubl(invoice([line("A", 1, 10.0)], po_no="PO-1"), profile, supplier, customer))
	assert amount(root, "cbc:BuyerReference") == "PO-1"


def test_rounding_adjustment_is_reported(be_parties):
	"""ERPNext rounded total 242.00 from 241.79: payable must match what the
	customer is asked to pay (BT-114 rounding amount)."""
	profile, supplier, customer = be_parties
	doc = invoice([line("A", 1, 199.83)], rounding_adjustment=0.21, disable_rounded_total=0)
	root = parse(build_ubl(doc, profile, supplier, customer))
	assert amount(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount") == "241.79"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableRoundingAmount") == "0.21"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "242.00"


def test_credit_note(be_parties):
	profile, supplier, customer = be_parties
	store.add("Sales Invoice", "ACC-SINV-0001", posting_date="2026-12-01")
	doc = invoice(
		[line("A", -1, 100.0)],
		name="ACC-SINV-0002",
		is_return=1,
		return_against="ACC-SINV-0001",
	)
	root = parse(build_ubl(doc, profile, supplier, customer))

	assert root.tag == f"{{{NS['cn']}}}CreditNote"
	assert amount(root, "cbc:CreditNoteTypeCode") == "381"
	assert amount(root, "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID") == "ACC-SINV-0001"
	assert amount(root, "cac:CreditNoteLine/cbc:CreditedQuantity") == "1.000000"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "121.00"


def test_ae_profile_invoice_uses_pint_ids():
	store.add("Company", "Zinye AE", company_name="Zinye AE", tax_id="100123456789003")
	store.add(
		"Address", "ZA", address_line1="Street", city="Dubai", country="United Arab Emirates", emirate="Dubai"
	)
	store.add("Customer", "Buyer LLC", customer_name="Buyer LLC", tax_id="100987654321003")
	store.add(
		"Address",
		"BL",
		address_line1="Street",
		city="Sharjah",
		country="United Arab Emirates",
		emirate="Sharjah",
	)
	profile = AeProfile()
	doc = invoice(
		[line("A", 1, 100.0)], company="Zinye AE", customer="Buyer LLC", currency="AED", taxes_rate=5.0
	)
	root = parse(
		build_ubl(
			doc,
			profile,
			party_from_company("Zinye AE", profile, "ZA"),
			party_from_customer("Buyer LLC", profile, "BL"),
		)
	)
	assert amount(root, "cbc:CustomizationID") == "urn:peppol:pint:billing-1@ae-1"
	assert (
		amount(root, "cac:AccountingSupplierParty/cac:Party/cac:PostalAddress/cbc:CountrySubentity") == "DXB"
	)
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "105.00"


def test_credit_note_with_rounding(be_parties):
	"""Return of 199.83 + 21% = -241.79, rounded total -242.00, adjustment -0.21."""
	profile, supplier, customer = be_parties
	store.add("Sales Invoice", "ACC-SINV-0001", posting_date="2026-12-01")
	doc = invoice(
		[line("A", -1, 199.83)],
		name="ACC-SINV-0003",
		is_return=1,
		return_against="ACC-SINV-0001",
		rounding_adjustment=-0.21,
		disable_rounded_total=0,
	)
	root = parse(build_ubl(doc, profile, supplier, customer))
	assert amount(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount") == "241.79"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableRoundingAmount") == "0.21"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "242.00"


def test_tax_inclusive_prices_use_net_amount(be_parties):
	"""Price entered as 121.00 including 21% VAT: ERPNext keeps amount 121
	but net_amount 100. The e-invoice must use the VAT-exclusive figure."""
	profile, supplier, customer = be_parties
	item = line("A", 1, 121.0, net_amount=100.0)
	root = parse(build_ubl(invoice([item]), profile, supplier, customer))
	assert amount(root, "cac:InvoiceLine/cbc:LineExtensionAmount") == "100.00"
	assert amount(root, "cac:InvoiceLine/cac:Price/cbc:PriceAmount") == "100.00"
	assert amount(root, "cac:LegalMonetaryTotal/cbc:PayableAmount") == "121.00"
