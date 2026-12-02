"""Generated invoices against the official Peppol BIS Billing 3.0 rules
(CEN EN 16931 + Peppol), the same checks every Peppol access point runs.

Needs the compiled rules: ``pip install saxonche && python tests/peppol/fetch_rules.py``.
Without them these tests are skipped locally; CI sets
EINVOICE_REQUIRE_PEPPOL_RULES so they fail there instead.
"""

import pytest

from einvoice_erpgulf.core.standards.ubl.builder import build_ubl
from tests.fake_frappe import store
from tests.peppol.validator import fatal
from tests.unit.test_ubl_builder import be_parties, invoice, line


def scenario_simple():
	return invoice([line("A", 2, 50.0), line("B", 1, 100.0)])


def scenario_mixed_rates():
	return invoice([line("A", 1, 100.0, tax_rate=21), line("B", 3, 9.99, tax_rate=6)])


def scenario_document_discount():
	return invoice(
		[line("A", 1, 100.0, net_amount=90.0, tax_rate=21), line("B", 1, 100.0, net_amount=90.0, tax_rate=6)],
		discount_amount=20.0,
		apply_discount_on="Net Total",
	)


def scenario_foreign_currency():
	return invoice([line("A", 1, 100.0)], currency="USD", conversion_rate=0.9)


def scenario_buyer_and_order_reference():
	return invoice([line("A", 1, 10.0)], custom_buyer_reference="DEPT-42", po_no="PO-9")


def scenario_rounded_total():
	return invoice([line("A", 1, 199.83)], rounding_adjustment=0.21, disable_rounded_total=0)


def scenario_credit_note():
	store.add("Sales Invoice", "ACC-SINV-0001", posting_date="2026-12-01")
	return invoice([line("A", -1, 100.0)], name="ACC-SINV-0002", is_return=1, return_against="ACC-SINV-0001")


def scenario_many_lines_rounding():
	"""Line amounts with half cents: totals must add up from rounded lines."""
	return invoice([line(f"I{i}", 3, 0.335, tax_rate=21) for i in range(7)])


def scenario_exempt_with_reason():
	return invoice(
		[line("A", 1, 100.0, tax_rate=0, category="E")],
		custom_vat_exemption_reason_code="VATEX-EU-132 - Exempt based on article 132 of Directive 2006/112/EC",
	)


def scenario_zero_rated():
	return invoice([line("A", 1, 100.0, tax_rate=0, category="Z"), line("B", 1, 50.0, tax_rate=21)])


def scenario_reverse_charge():
	return invoice(
		[line("A", 1, 100.0, tax_rate=0, category="AE")],
		custom_vat_exemption_reason_code="VATEX-EU-AE - Reverse charge",
	)


def scenario_exempt_and_reverse_charge_lines():
	"""Two exemption categories on one invoice: each needs its own reason,
	taken from the line's Item Tax Template, not one invoice-wide reason."""
	exempt = line("A", 1, 100.0, tax_rate=0, category="E")
	reverse = line("B", 1, 50.0, tax_rate=0, category="AE")
	store.docs[
		("Item Tax Template", exempt.item_tax_template)
	].custom_vat_exemption_reason_code = "VATEX-EU-132 - Exempt based on article 132 of Directive 2006/112/EC"
	store.docs[
		("Item Tax Template", reverse.item_tax_template)
	].custom_vat_exemption_reason_code = "VATEX-EU-AE - Reverse charge"
	return invoice([exempt, reverse, line("C", 1, 10.0, tax_rate=21)])


def scenario_fractional_quantity():
	return invoice([line("A", 2.5, 13.37, tax_rate=21)])


SCENARIOS = {name[len("scenario_") :]: fn for name, fn in globals().items() if name.startswith("scenario_")}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_belgian_invoice_passes_peppol_bis_rules(be_parties, scenario):  # noqa: F811
	profile, supplier, customer = be_parties
	xml = build_ubl(SCENARIOS[scenario](), profile, supplier, customer)
	errors = fatal(xml)
	assert errors == [], "\n".join(f"{e['id']}: {e['text']}  @ {e['location']}" for e in errors)
