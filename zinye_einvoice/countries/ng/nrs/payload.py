"""ERPNext Sales Invoice -> NRS invoice JSON (UBL 2.1 data model, sent as JSON).

    from zinye_einvoice.countries.ng.nrs.payload import build_invoice
    body = build_invoice(doc, profile, irn=..., business_id=...)

Amounts follow the same rules as the UBL builder (core/standards/ubl), so the
document adds up exactly: each line is ERPNext's net_amount (VAT exclusive,
document discount already spread over the lines) rounded to 2 decimals; tax
is computed per (category, rate) bucket from the rounded figures; totals are
sums of rounded figures. Amounts are in the invoice currency; the tax
currency is always NGN. Credit notes carry positive amounts, like UBL.

Field names follow the NRS API v1.1 invoice schema
(einvoice.nrs.gov.ng/docs, System Integrators > Invoice Schema). Empty
optional fields are left out; so is the buyer party on a B2C receipt.
"""

import re
from collections import OrderedDict

import frappe

from zinye_einvoice.core.standards.ubl.builder import _line_tax
from zinye_einvoice.countries.ng.nrs import codes as nrs_codes


# ---------------------------------------------------------------- small helpers
def compact(value):
	"""Drop None, empty strings, empty lists and empty dicts, recursively."""
	if isinstance(value, dict):
		out = {k: compact(v) for k, v in value.items()}
		return {k: v for k, v in out.items() if v not in (None, "", [], {})}
	if isinstance(value, list):
		out = [compact(v) for v in value]
		return [v for v in out if v not in (None, "", [], {})]
	return value


def phone(value):
	"""Nigerian numbers in international form: '0803 123 4567' -> '+2348031234567'."""
	digits = "".join(c for c in (value or "") if c.isdigit() or c == "+")
	if not digits:
		return None
	if digits.startswith("+"):
		return digits
	if digits.startswith("234"):
		return "+" + digits
	if digits.startswith("0") and len(digits) == 11:
		return "+234" + digits[1:]
	return None  # NRS needs the country code ("must start with +"); the field is optional


LGA_CODE = re.compile(r"^NG-[A-Z]{2}-[A-Z0-9]+$")


def lga_code(value):
	"""The LGA as NRS codes it (NG-AB-ANO, resources/lgas), or None for free text."""
	value = (value or "").strip().upper()
	return value if LGA_CODE.match(value) else None


def time_of_day(value):
	"""posting_time (timedelta, time or '9:05:01.123') -> '09:05:01'."""
	if value is None or value == "":
		return None
	if hasattr(value, "total_seconds"):
		seconds = int(value.total_seconds())
		return f"{seconds // 3600 % 24:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
	text = str(value).split(".")[0]
	parts = [int(p) for p in text.split(":")] + [0, 0]
	return f"{parts[0]:02d}:{parts[1]:02d}:{parts[2]:02d}"


def date_only(value):
	return str(value)[:10] if value else None


# ---------------------------------------------------------------- parties
def postal_address(address, profile):
	if not address:
		return None
	country, subdivision = profile.resolve_address_codes(address)
	domestic = country == profile.country_code
	return {
		"street_name": ", ".join(
			p for p in (address.get("address_line1"), address.get("address_line2")) if p
		),
		"city_name": address.get("city"),
		"postal_zone": address.get("pincode"),
		"lga": lga_code(address.get(profile.lga_field)) if domestic else None,
		"state": profile.state_code(subdivision) if domestic else subdivision,
		"country": country,
	}


def supplier_party(doc, profile):
	"""Our company, with the invoice's company address."""
	company = frappe.get_doc("Company", doc.company)
	address_name = doc.get("company_address")
	address = frappe.get_doc("Address", address_name) if address_name else None
	return {
		"party_name": company.get("company_name") or doc.company,
		"tin": (company.get("tax_id") or "").strip() or None,
		"email": company.get("email") or (address.get("email_id") if address else None),
		"telephone": phone(company.get("phone_no") or (address.get("phone") if address else None)),
		"business_description": company.get("company_description"),
		"postal_address": postal_address(address, profile),
	}


def customer_party(doc, profile):
	"""The buyer, with the invoice's customer address. None on a B2C receipt
	for a buyer without a TIN (NRS: the buyer's tin and email are mandatory
	whenever the party is sent)."""
	customer = frappe.get_doc("Customer", doc.customer)
	address_name = doc.get("customer_address")
	address = frappe.get_doc("Address", address_name) if address_name else None
	tin = profile.buyer_tin(customer.get("tax_id"), customer.get("custom_rc_number"))
	if not tin and profile.invoice_kind(doc) == "B2C":
		return None
	return {
		"party_name": customer.get("customer_name") or doc.customer,
		"tin": tin,
		"email": customer.get("email_id") or (address.get("email_id") if address else None),
		"telephone": phone(customer.get("mobile_no") or (address.get("phone") if address else None)),
		"postal_address": postal_address(address, profile),
	}


# ---------------------------------------------------------------- the builder
def invoice_type_code(doc, profile):
	if doc.get("is_debit_note"):
		return profile.invoice_type_codes["debit_note"]
	if doc.get("is_return"):
		return profile.invoice_type_codes["credit_note"]
	return profile.invoice_type_codes["invoice"]


def billing_reference(doc):
	"""Credit / debit notes point at the original invoice's IRN."""
	original = doc.get("return_against")
	if not original:
		return None
	row = frappe.db.get_value(doc.doctype, original, ["custom_nrs_irn", "posting_date"], as_dict=True) or {}
	if not row.get("custom_nrs_irn"):
		frappe.throw(
			frappe._("{0} is against {1}, which has no IRN yet. Send {1} to NRS first.").format(
				doc.name, original
			)
		)
	return [{"irn": row["custom_nrs_irn"], "issue_date": date_only(row.get("posting_date"))}]


def payment_status(doc):
	if doc.get("is_return"):
		return nrs_codes.PAYMENT_PENDING
	outstanding = doc.get("outstanding_amount")
	if outstanding is not None and float(outstanding) == 0 and float(doc.get("grand_total") or 0):
		return nrs_codes.PAYMENT_PAID
	return nrs_codes.PAYMENT_PENDING


def build_invoice(doc, profile, irn, business_id, supplier=None, customer=None):
	"""The NRS invoice JSON (a dict) for a submitted Sales Invoice."""
	m = profile.money
	dec = profile.dec

	def rounded(value):
		return dec(m(value))

	def amount(value):
		return float(m(abs(value)))

	currency = doc.get("currency") or profile.currency
	kind = profile.invoice_kind(doc)

	buckets = OrderedDict()  # (category, rate) -> taxable amount
	line_total = dec(0)
	lines = []
	for item in doc.items:
		category, rate = _line_tax(doc, item, profile)
		net = rounded(item.net_amount if item.get("net_amount") is not None else item.amount)
		line_total += net
		buckets[(category, rate)] = buckets.get((category, rate), dec(0)) + net
		description = frappe.utils.strip_html(item.get("description") or "")[:1000] or None
		line_kind, code = profile.line_classification(item) or ("hsn", None)
		category_text = item.get("item_group")
		lines.append(
			{
				# goods: HSN code + product category; services: ISIC code + service category
				"hsn_code": code if line_kind == "hsn" else None,
				"product_category": category_text if line_kind == "hsn" else None,
				"isic_code": code if line_kind == "isic" else None,
				"service_category": category_text if line_kind == "isic" else None,
				"invoiced_quantity": float(profile.qty(abs(float(item.qty or 0)))),
				"line_extension_amount": amount(net),
				"item": {
					"name": item.get("item_name") or item.get("item_code"),
					"description": description,
					"sellers_item_identification": item.get("item_code"),
				},
				"price": {
					"price_amount": amount(item.get("net_rate") or item.get("rate") or 0),
					"base_quantity": 1,
					"price_unit": profile.uom_to_unece(item.get("uom")),  # resources/invoice-quantity-codes
				},
			}
		)

	subtotals = []
	tax_total = dec(0)
	for (category, rate), taxable in buckets.items():
		tax = rounded(taxable * dec(rate) / 100)
		tax_total += tax
		subtotals.append(
			{
				"taxable_amount": amount(taxable),
				"tax_amount": amount(tax),
				"tax_category": {"id": nrs_codes.TAX_CATEGORY_IDS[category], "percent": float(rate)},
			}
		)

	tax_inclusive = line_total + tax_total
	rounding = dec(0)
	if not doc.get("disable_rounded_total"):
		rounding = rounded(doc.get("rounding_adjustment") or 0)
	payable = tax_inclusive + rounding  # all signed like ERPNext (negative on a return)

	means = nrs_codes.DEFAULT_PAYMENT_MEANS
	if doc.get("custom_payment_means_codes"):
		means = profile.split_code(doc.custom_payment_means_codes)[0]

	if supplier is None:
		supplier = supplier_party(doc, profile)
	if customer is None:
		customer = customer_party(doc, profile)

	body = {
		"business_id": business_id,
		"irn": irn,
		"invoice_kind": kind,
		"issue_date": date_only(doc.posting_date),
		"issue_time": time_of_day(doc.get("posting_time")),
		"due_date": None if doc.get("is_return") else date_only(doc.get("due_date")),
		"tax_point_date": date_only(doc.posting_date),
		"invoice_type_code": invoice_type_code(doc, profile),
		"payment_status": payment_status(doc),
		"note": doc.get("custom_invoice_note"),
		"document_currency_code": currency,
		"tax_currency_code": profile.currency,
		"buyer_reference": doc.get("custom_buyer_reference"),
		"order_reference": doc.get("po_no"),
		"billing_reference": billing_reference(doc)
		if (doc.get("is_return") or doc.get("is_debit_note"))
		else None,
		"accounting_supplier_party": supplier,
		"accounting_customer_party": customer,
		"payment_means": [
			{
				"payment_means_code": means,
				"payment_due_date": None if doc.get("is_return") else date_only(doc.get("due_date")),
			}
		],
		"tax_total": [{"tax_amount": amount(tax_total), "tax_subtotal": subtotals}],
		"legal_monetary_total": {
			"line_extension_amount": amount(line_total),
			"tax_exclusive_amount": amount(line_total),
			"tax_inclusive_amount": amount(tax_inclusive),
			"payable_amount": amount(payable),
		},
		"invoice_line": lines,
	}
	return compact(body)
