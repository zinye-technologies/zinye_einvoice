"""Which tax on a Nigerian invoice is VAT, and at what rate.

ERPNext keeps every tax on an invoice in one table (Sales Taxes and
Charges), so a row for withholding tax, stamp duty or a levy sits next to
VAT. Only VAT goes into the NRS tax_total. A row counts as VAT when its
account (or, failing that, its description) says VAT or "value added",
e.g. ERPNext's own "VAT - ZT" account. Everything else is left out.

The standard VAT rate is 7.5 % (Nigeria Tax Act 2025). ERPNext's Nigeria
setup still creates a 5 % template, so an invoice at any other standard
rate is refused before it reaches NRS (profile.validate_document).
"""

import re

import frappe

from zinye_einvoice.countries.ng.nrs.codes import STANDARD_VAT_RATE

_VAT_WORDS = re.compile(r"(?<![a-z])vat(?![a-z])|value[\s-]*added", re.IGNORECASE)

# ERPNext charge types that apply a percentage to the net total, i.e. VAT-like.
PERCENT_CHARGE_TYPES = ("On Net Total", "On Previous Row Total", "On Previous Row Amount")


def is_vat_text(text):
	return bool(text and _VAT_WORDS.search(str(text)))


def is_vat_row(row):
	"""A Sales Taxes and Charges row that is VAT (by account, else description)."""
	account = row.get("account_head")
	if account:
		return is_vat_text(account)
	return is_vat_text(row.get("description"))


def vat_rows(doc):
	return [t for t in (doc.get("taxes") or []) if is_vat_row(t)]


def line_vat_rate(doc, item):
	"""The VAT rate (%) on one line: its item-wise VAT rate when the line has
	an Item Tax Template, else the invoice's VAT rows. Non-VAT accounts are
	ignored either way."""
	raw = item.get("item_tax_rate")
	if raw:
		try:
			parsed = frappe.parse_json(raw) or {}
		except Exception:
			parsed = {}
		vat = [float(v or 0) for account, v in parsed.items() if is_vat_text(account)]
		if vat:
			return sum(vat)
	return sum(float(t.rate or 0) for t in vat_rows(doc) if t.get("charge_type") in PERCENT_CHARGE_TYPES)


def line_tax(doc, item, profile):
	"""(category code, VAT rate %) for one line: S / Z / E from the Item Tax
	Template or the invoice, and the rate from VAT rows only."""
	category = None
	if item.get("item_tax_template"):
		category = frappe.db.get_value("Item Tax Template", item.item_tax_template, "custom_vat_category")
	category = profile.tax_category_code(category or doc.get("custom_vat_category") or "S")
	rate = line_vat_rate(doc, item) if category == "S" else 0.0
	return category, rate


def rate_problems(doc, profile):
	"""Lines whose standard-rated VAT is not 7.5 %: [(line label, rate)]."""
	out = []
	for idx, item in enumerate(doc.get("items") or [], start=1):
		category, rate = line_tax(doc, item, profile)
		if category == "S" and abs(float(rate) - STANDARD_VAT_RATE) > 0.0001:
			out.append((item.get("item_code") or item.get("item_name") or str(idx), rate))
	return out
