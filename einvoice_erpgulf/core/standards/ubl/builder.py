"""UBL 2.1 Invoice / CreditNote builder, driven by a country profile.

Used by adapters whose provider takes the Peppol document itself (every
European access point; some PINT providers) rather than a provider JSON.
The builder reads only ERPNext fields and asks the profile for every code,
so the same function produces a PINT-OM invoice and a BIS 3.0 invoice.

    from einvoice_erpgulf.core.standards.ubl.builder import build_ubl
    xml_bytes = build_ubl(doc, profile, supplier=..., customer=...)

``supplier`` / ``customer`` are PartyInfo dicts (see ``party_from_company`` /
``party_from_customer``); adapters may build them themselves when a
provider needs something unusual.

Coverage: header, parties, payment means and terms, document-level
allowance (invoice discount), tax total with one subtotal per category and
rate, legal monetary total, lines with price and classified tax category.
That is enough for EN 16931 and PINT "billing" and "self-billing"; country
extensions (PINT-AE's BTAE fields, XRechnung's Leitweg-ID) are added by the
country profile through ``extend_header`` / ``extend_line`` hooks.
"""

import xml.etree.ElementTree as ET
from collections import OrderedDict

import frappe

NS = {
	"inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
	"cn": "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2",
	"cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
	"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
for prefix, uri in NS.items():
	if prefix not in ("inv", "cn"):
		ET.register_namespace(prefix, uri)


def _q(prefix, tag):
	return f"{{{NS[prefix]}}}{tag}"


def _add(parent, prefix, tag, text=None, **attrs):
	el = ET.SubElement(parent, _q(prefix, tag), {k: str(v) for k, v in attrs.items() if v is not None})
	if text is not None:
		el.text = str(text)
	return el


# VAT categories that carry an exemption reason in their VAT breakdown
EXEMPTION_CATEGORIES = ("E", "AE", "O", "G", "K")


# ---------------------------------------------------------------- party helpers
def party_from_company(company_name, profile, address_name=None, endpoint_id=None):
	"""PartyInfo for our own company (seller on a sales invoice)."""
	company = frappe.get_doc("Company", company_name)
	address = frappe.get_doc("Address", address_name) if address_name else None
	tax_id = company.get("tax_id")
	if endpoint_id:
		endpoint_id, scheme = profile.endpoint(endpoint_id)
	else:
		endpoint_id, scheme = profile.endpoint_id_from_tax_id(tax_id), profile.endpoint_scheme
	return {
		"name": company.company_name,
		"registration_name": company.company_name,
		"tax_id": tax_id,
		"endpoint_id": endpoint_id,
		"endpoint_scheme": scheme,
		"address": address,
		"email": company.get("email"),
		"phone": company.get("phone_no"),
	}


def party_from_customer(customer_name, profile, address_name=None, endpoint_id=None):
	"""PartyInfo for the buyer (Customer) or, on a purchase, the Supplier."""
	doctype = "Customer" if frappe.db.exists("Customer", customer_name) else "Supplier"
	party = frappe.get_doc(doctype, customer_name)
	address = frappe.get_doc("Address", address_name) if address_name else None
	tax_id = party.get("tax_id")
	stored = party.get("custom_peppol_id")
	endpoint_id, scheme = profile.endpoint(stored) if stored else (endpoint_id or profile.endpoint_id_from_tax_id(tax_id), profile.endpoint_scheme)
	return {
		"name": party.get("customer_name") or party.get("supplier_name") or customer_name,
		"registration_name": party.get("customer_name") or party.get("supplier_name") or customer_name,
		"tax_id": tax_id,
		"endpoint_id": endpoint_id,
		"endpoint_scheme": scheme,
		"address": address,
		"email": party.get("email_id"),
		"phone": party.get("mobile_no"),
	}


def _party(parent, prefix_tag, info, profile):
	wrapper = _add(parent, "cac", prefix_tag)
	party = _add(wrapper, "cac", "Party")
	if info.get("endpoint_id"):
		_add(party, "cbc", "EndpointID", info["endpoint_id"], schemeID=info.get("endpoint_scheme"))
	# PartyIdentification carries the scheme's own identifier (for 0208 the bare
	# 10-digit enterprise number), not the VAT number with its country prefix.
	if info.get("endpoint_id"):
		pid = _add(party, "cac", "PartyIdentification")
		_add(pid, "cbc", "ID", info["endpoint_id"], schemeID=info.get("endpoint_scheme"))
	pn = _add(party, "cac", "PartyName")
	_add(pn, "cbc", "Name", info["name"])

	address = info.get("address")
	pa = _add(party, "cac", "PostalAddress")
	if address:
		country, subdivision = profile.resolve_address_codes(address)
		_add(pa, "cbc", "StreetName", address.get("address_line1"))
		if address.get("address_line2"):
			_add(pa, "cbc", "AdditionalStreetName", address.get("address_line2"))
		_add(pa, "cbc", "CityName", address.get("city"))
		if address.get("pincode"):
			_add(pa, "cbc", "PostalZone", address.get("pincode"))
		if subdivision:
			_add(pa, "cbc", "CountrySubentity", subdivision)
		c = _add(pa, "cac", "Country")
		_add(c, "cbc", "IdentificationCode", country)
	else:
		c = _add(pa, "cac", "Country")
		_add(c, "cbc", "IdentificationCode", profile.country_code)

	if info.get("tax_id"):
		pts = _add(party, "cac", "PartyTaxScheme")
		_add(pts, "cbc", "CompanyID", info["tax_id"])
		ts = _add(pts, "cac", "TaxScheme")
		_add(ts, "cbc", "ID", "VAT")

	ple = _add(party, "cac", "PartyLegalEntity")
	_add(ple, "cbc", "RegistrationName", info.get("registration_name") or info["name"])
	if info.get("legal_id"):
		_add(ple, "cbc", "CompanyID", info["legal_id"], schemeID=info.get("legal_id_scheme"))

	if info.get("email") or info.get("phone"):
		ct = _add(party, "cac", "Contact")
		if info.get("phone"):
			_add(ct, "cbc", "Telephone", info["phone"])
		if info.get("email"):
			_add(ct, "cbc", "ElectronicMail", info["email"])
	return wrapper


# ---------------------------------------------------------------- tax helpers
def _line_tax(doc, item, profile):
	"""(category code, rate %) for an invoice line."""
	category = None
	if item.get("item_tax_template"):
		category = frappe.db.get_value("Item Tax Template", item.item_tax_template, "custom_vat_category")
	category = profile.tax_category_code(category or doc.get("custom_vat_category") or "S")

	rate = 0.0
	item_rates = item.get("item_tax_rate")
	if item_rates:
		try:
			parsed = frappe.parse_json(item_rates) or {}
			rate = float(next(iter(parsed.values()), 0) or 0)
		except Exception:
			rate = 0.0
	if not rate:
		rate = sum(float(t.rate or 0) for t in doc.get("taxes", []) if t.charge_type in ("On Net Total", "On Previous Row Total", "On Previous Row Amount"))
	if category in ("Z", "E", "AE", "O", "G", "K"):
		rate = 0.0
	return category, rate


def _exemption_reason(doc, item):
	"""VAT exemption reason for a line: its Item Tax Template's, else the
	invoice's. Each exempt-type category needs its own reason (BR-E-10,
	BR-AE-10, ...), so one invoice-wide value is only the fallback."""
	reason = None
	if item.get("item_tax_template"):
		reason = frappe.db.get_value(
			"Item Tax Template", item.item_tax_template, "custom_vat_exemption_reason_code"
		)
	return reason or doc.get("custom_vat_exemption_reason_code")


# ---------------------------------------------------------------- payment helpers
def _company_iban(company):
	"""IBAN of the company's (default) company bank account, for BR-61."""
	row = frappe.db.get_value(
		"Bank Account",
		{"company": company, "is_company_account": 1, "disabled": 0},
		["iban", "bank_account_no"],
		order_by="is_default desc",
		as_dict=True,
	)
	return ((row.iban or row.bank_account_no) or "").replace(" ", "") if row else None


# ---------------------------------------------------------------- the builder
def build_ubl(doc, profile, supplier, customer, self_billing=False, note=None):
	"""Return the UBL document as UTF-8 bytes.

	doc: Sales Invoice or Purchase Invoice. supplier / customer: PartyInfo
	dicts (seller and buyer in UBL terms; on a self-billed purchase invoice the
	adapter passes them already swapped).
	"""
	is_credit = bool(doc.get("is_return"))
	root_prefix = "cn" if is_credit else "inv"
	root_tag = "CreditNote" if is_credit else "Invoice"
	root = ET.Element(_q(root_prefix, root_tag))

	process = profile.process_self_billing if self_billing else profile.process_billing
	_add(root, "cbc", "CustomizationID", process["customization_id"])
	_add(root, "cbc", "ProfileID", process["profile_id"])
	_add(root, "cbc", "ID", doc.name)
	_add(root, "cbc", "IssueDate", str(doc.posting_date))
	if not is_credit and doc.get("due_date"):
		_add(root, "cbc", "DueDate", str(doc.due_date))
	type_key = ("self_billed_credit_note" if is_credit else "self_billed_invoice") if self_billing else ("credit_note" if is_credit else "invoice")
	_add(root, "cbc", "CreditNoteTypeCode" if is_credit else "InvoiceTypeCode", profile.invoice_type_codes[type_key])
	if note or doc.get("custom_invoice_note"):
		_add(root, "cbc", "Note", note or doc.get("custom_invoice_note"))
	# Amounts are in the invoice currency, so that is the document currency
	# (BT-5). When it differs from the country's tax currency, the VAT total
	# is also given in the tax currency (BT-6 / BT-111) further down.
	currency = doc.currency or profile.currency
	tax_currency = profile.currency if profile.currency and profile.currency != currency else None
	_add(root, "cbc", "DocumentCurrencyCode", currency)
	if tax_currency:
		_add(root, "cbc", "TaxCurrencyCode", tax_currency)

	# BT-10 buyer reference: the dedicated field, else the PO number (as before).
	# With both, the PO number goes to the order reference (BT-13).
	buyer_reference = doc.get("custom_buyer_reference") or doc.get("po_no")
	if buyer_reference:
		_add(root, "cbc", "BuyerReference", buyer_reference)
	if doc.get("custom_buyer_reference") and doc.get("po_no"):
		order = _add(root, "cac", "OrderReference")
		_add(order, "cbc", "ID", doc.po_no)

	if is_credit and doc.get("return_against"):
		br = _add(root, "cac", "BillingReference")
		idr = _add(br, "cac", "InvoiceDocumentReference")
		_add(idr, "cbc", "ID", doc.return_against)
		issue = frappe.db.get_value(doc.doctype, doc.return_against, "posting_date")
		if issue:
			_add(idr, "cbc", "IssueDate", str(issue))

	profile.extend_header(root, doc) if hasattr(profile, "extend_header") else None

	_party(root, "AccountingSupplierParty", supplier, profile)
	_party(root, "AccountingCustomerParty", customer, profile)

	# payment means / terms
	means_code = "30"
	if doc.get("custom_payment_means_codes"):
		means_code = profile.split_code(doc.custom_payment_means_codes)[0]
	pm = _add(root, "cac", "PaymentMeans")
	_add(pm, "cbc", "PaymentMeansCode", means_code)
	# BR-61: a credit transfer needs the payee's account (IBAN)
	if means_code in ("30", "58") and doc.doctype == "Sales Invoice":
		iban = _company_iban(doc.company)
		if iban:
			acc = _add(pm, "cac", "PayeeFinancialAccount")
			_add(acc, "cbc", "ID", iban)
	if doc.get("payment_terms_template"):
		pt = _add(root, "cac", "PaymentTerms")
		_add(pt, "cbc", "Note", doc.payment_terms_template)

	sign = -1 if is_credit else 1
	m = profile.money

	# Lines and tax buckets. Every amount is rounded to the currency's
	# decimals first and the totals are sums of the rounded figures, so the
	# document adds up exactly (BR-CO-10, BR-CO-14, BR-CO-15, BR-CO-16).
	#
	# The line amount is ERPNext's net_amount: exclusive of VAT (also for
	# tax-inclusive prices) and with any document discount already spread
	# over the lines by ERPNext. So no document-level allowance is added;
	# subtracting discount_amount again would count the discount twice.
	def rounded(value):
		return profile.dec(m(value))

	buckets = OrderedDict()  # (category, rate) -> taxable amount (signed)
	reasons = {}  # category -> exemption reason (first line that has one)
	line_total = profile.dec(0)
	lines = []
	for idx, item in enumerate(doc.items, start=1):
		category, rate = _line_tax(doc, item, profile)
		if category in EXEMPTION_CATEGORIES and not reasons.get(category):
			reasons[category] = _exemption_reason(doc, item)
		net = rounded(item.net_amount if item.get("net_amount") is not None else item.amount)
		line_total += net
		buckets[(category, rate)] = buckets.get((category, rate), profile.dec(0)) + net
		lines.append((idx, item, category, rate, net))

	subtotals = [
		(category, rate, taxable, rounded(taxable * profile.dec(rate) / 100))
		for (category, rate), taxable in buckets.items()
	]
	tax_total_amount = sum((tax for *_, tax in subtotals), profile.dec(0))

	tt = _add(root, "cac", "TaxTotal")
	_add(tt, "cbc", "TaxAmount", m(abs(tax_total_amount)), currencyID=currency)
	for category, rate, taxable, tax in subtotals:
		st = _add(tt, "cac", "TaxSubtotal")
		_add(st, "cbc", "TaxableAmount", m(abs(taxable)), currencyID=currency)
		_add(st, "cbc", "TaxAmount", m(abs(tax)), currencyID=currency)
		tc = _add(st, "cac", "TaxCategory")
		_add(tc, "cbc", "ID", category)
		_add(tc, "cbc", "Percent", profile.num(rate))
		reason = reasons.get(category)
		if reason:
			code, text = profile.split_code(reason)
			_add(tc, "cbc", "TaxExemptionReasonCode", code)
			_add(tc, "cbc", "TaxExemptionReason", text)
		ts = _add(tc, "cac", "TaxScheme")
		_add(ts, "cbc", "ID", "VAT")

	if tax_currency:
		# BT-111: VAT total in the tax (company) currency, no subtotals.
		base_tax = doc.get("base_total_taxes_and_charges")
		if base_tax is None:
			base_tax = abs(tax_total_amount) * profile.dec(doc.get("conversion_rate") or 1)
		ttc = _add(root, "cac", "TaxTotal")
		_add(ttc, "cbc", "TaxAmount", m(abs(profile.dec(base_tax))), currencyID=tax_currency)

	tax_exclusive = line_total
	tax_inclusive = tax_exclusive + tax_total_amount

	# BT-114: ERPNext's rounding adjustment, so the payable amount is the
	# rounded total the customer is asked to pay.
	rounding = profile.dec(0)
	if not doc.get("disable_rounded_total"):
		rounding = rounded(doc.get("rounding_adjustment") or 0)
	payable = tax_inclusive + rounding

	lmt = _add(root, "cac", "LegalMonetaryTotal")
	_add(lmt, "cbc", "LineExtensionAmount", m(abs(line_total)), currencyID=currency)
	_add(lmt, "cbc", "TaxExclusiveAmount", m(abs(tax_exclusive)), currencyID=currency)
	_add(lmt, "cbc", "TaxInclusiveAmount", m(abs(tax_inclusive)), currencyID=currency)
	if rounding:
		_add(lmt, "cbc", "PayableRoundingAmount", m(rounding * sign), currencyID=currency)
	_add(lmt, "cbc", "PayableAmount", m(abs(payable)), currencyID=currency)

	qty_tag = "CreditedQuantity" if is_credit else "InvoicedQuantity"
	line_tag = "CreditNoteLine" if is_credit else "InvoiceLine"
	for idx, item, category, rate, net in lines:
		ln = _add(root, "cac", line_tag)
		_add(ln, "cbc", "ID", idx)
		_add(ln, "cbc", qty_tag, profile.qty(abs(float(item.qty or 0))), unitCode=profile.uom_to_unece(item.uom))
		_add(ln, "cbc", "LineExtensionAmount", m(abs(net)), currencyID=currency)
		it = _add(ln, "cac", "Item")
		if item.get("description") and item.description != item.item_name:
			_add(it, "cbc", "Description", frappe.utils.strip_html(item.description)[:1000])
		_add(it, "cbc", "Name", item.item_name or item.item_code)
		if item.get("item_code"):
			sid = _add(it, "cac", "SellersItemIdentification")
			_add(sid, "cbc", "ID", item.item_code)
		ctc = _add(it, "cac", "ClassifiedTaxCategory")
		_add(ctc, "cbc", "ID", category)
		_add(ctc, "cbc", "Percent", profile.num(rate))
		ts = _add(ctc, "cac", "TaxScheme")
		_add(ts, "cbc", "ID", "VAT")
		pr = _add(ln, "cac", "Price")
		_add(pr, "cbc", "PriceAmount", m(abs(float(item.net_rate or item.rate or 0))), currencyID=currency)
		profile.extend_line(ln, doc, item) if hasattr(profile, "extend_line") else None

	ET.register_namespace("", NS[root_prefix])
	return ET.tostring(root, encoding="utf-8", xml_declaration=True)
