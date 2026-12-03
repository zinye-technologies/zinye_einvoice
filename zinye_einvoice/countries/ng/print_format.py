"""The "Nigeria E-Invoice" print format for Sales Invoice.

Installed only on sites with a Nigerian Company (NgProfile.install, run on
migrate and when such a Company is created). It is not made the default:
pick it under Customize Form > Default Print Format, or in the print view.

A printed invoice counts only once NRS has signed it, so the IRN and the QR
code are on the page; a draft or an unsent invoice says so instead. The
template reads only fields the app fills, and nrs_qr_image (hooks.py jinja).
"""

import frappe

PRINT_FORMAT = "Nigeria E-Invoice"

HTML = """
{%- set company = frappe.get_doc("Company", doc.company) -%}
{%- set customer_tin = frappe.db.get_value("Customer", doc.customer, "tax_id") -%}
<style>
	.ng-einv { font-size: 12px; }
	.ng-einv h2 { margin: 0 0 4px; }
	.ng-einv table.lines { width: 100%; border-collapse: collapse; margin-top: 12px; }
	.ng-einv table.lines th, .ng-einv table.lines td { border-bottom: 1px solid #ddd; padding: 4px 6px; }
	.ng-einv .right { text-align: right; }
	.ng-einv .muted { color: #666; }
	.ng-einv .nrs { margin-top: 16px; border: 1px solid #ccc; padding: 8px; }
	.ng-einv .warn { color: #b00; font-weight: bold; }
</style>
<div class="ng-einv">
	<table width="100%"><tr>
		<td width="60%">
			<h2>{{ company.company_name }}</h2>
			<div>{{ _("TIN") }}: {{ company.tax_id or "" }}</div>
			{% if doc.company_address_display %}<div class="muted">{{ doc.company_address_display }}</div>{% endif %}
		</td>
		<td width="40%" class="right">
			<h2>{% if doc.is_return %}{{ _("Credit Note") }}{% elif doc.is_debit_note %}{{ _("Debit Note") }}{% else %}{{ _("Tax Invoice") }}{% endif %}</h2>
			<div>{{ doc.name }}</div>
			<div>{{ _("Date") }}: {{ frappe.utils.formatdate(doc.posting_date) }}</div>
			{% if doc.due_date and not doc.is_return %}<div>{{ _("Due") }}: {{ frappe.utils.formatdate(doc.due_date) }}</div>{% endif %}
			{% if doc.is_return and doc.return_against %}<div>{{ _("Against") }}: {{ doc.return_against }}</div>{% endif %}
		</td>
	</tr></table>

	<div style="margin-top: 12px;">
		<b>{{ _("Bill To") }}:</b> {{ doc.customer_name }}
		{% if customer_tin %}<br>{{ _("TIN") }}: {{ customer_tin }}{% endif %}
		{% if doc.address_display %}<div class="muted">{{ doc.address_display }}</div>{% endif %}
	</div>

	<table class="lines">
		<thead><tr>
			<th>#</th><th>{{ _("Item") }}</th><th class="right">{{ _("Qty") }}</th>
			<th class="right">{{ _("Rate") }}</th><th class="right">{{ _("Amount") }}</th>
		</tr></thead>
		<tbody>
		{% for row in doc.items %}
			<tr>
				<td>{{ row.idx }}</td>
				<td>{{ row.item_name }}{% if row.custom_hs_code_ %} <span class="muted">({{ row.custom_hs_code_ }})</span>{% endif %}</td>
				<td class="right">{{ row.get_formatted("qty") }} {{ row.uom or "" }}</td>
				<td class="right">{{ row.get_formatted("net_rate", doc) }}</td>
				<td class="right">{{ row.get_formatted("net_amount", doc) }}</td>
			</tr>
		{% endfor %}
		</tbody>
	</table>

	<table width="100%" style="margin-top: 8px;"><tr><td width="55%"></td><td width="45%">
		<table width="100%">
			<tr><td>{{ _("Net Total") }}</td><td class="right">{{ doc.get_formatted("net_total") }}</td></tr>
			{% for tax in doc.taxes %}{% if tax.tax_amount %}
			<tr><td>{{ tax.description }}</td><td class="right">{{ tax.get_formatted("tax_amount", doc) }}</td></tr>
			{% endif %}{% endfor %}
			{% if doc.rounding_adjustment and not doc.disable_rounded_total %}
			<tr><td>{{ _("Rounding") }}</td><td class="right">{{ doc.get_formatted("rounding_adjustment") }}</td></tr>
			{% endif %}
			<tr><td><b>{{ _("Total") }}</b></td><td class="right"><b>{{ doc.get_formatted("rounded_total" if (doc.rounded_total and not doc.disable_rounded_total) else "grand_total") }}</b></td></tr>
		</table>
	</td></tr></table>

	<div class="nrs">
		{% if doc.custom_nrs_irn %}
		<table width="100%"><tr>
			<td>
				<div><b>{{ _("NRS e-invoice") }}</b></div>
				<div>{{ _("IRN") }}: {{ doc.custom_nrs_irn }}</div>
				<div class="muted">{{ _("Signed by the Nigeria Revenue Service. Scan the QR code to verify.") }}</div>
			</td>
			<td class="right" width="160">
				{% set qr = nrs_qr_image(doc) %}
				{% if qr %}<img src="{{ qr }}" style="width: 140px; height: 140px;">{% endif %}
			</td>
		</tr></table>
		{% else %}
		<div class="warn">{{ _("Not yet signed by NRS. This document is not a valid tax invoice until it has an IRN.") }}</div>
		{% endif %}
	</div>
</div>
"""


def install():
	"""Create or refresh the print format. Leaves its disabled flag and the
	site's default print format alone."""
	values = {
		"doc_type": "Sales Invoice",
		"module": "E-Invoice",
		"standard": "No",
		"custom_format": 1,
		"print_format_type": "Jinja",
		"html": HTML.strip(),
	}
	if frappe.db.exists("Print Format", PRINT_FORMAT):
		doc = frappe.get_doc("Print Format", PRINT_FORMAT)
		if all(doc.get(k) == v for k, v in values.items()):
			return
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc({"doctype": "Print Format", "name": PRINT_FORMAT, **values}).insert(
			ignore_permissions=True
		)
