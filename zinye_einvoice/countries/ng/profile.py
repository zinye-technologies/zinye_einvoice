"""Nigeria: NRS Merchant Buyer Solution (MBS), pre-clearance for B2B and B2G.

Not Peppol: the document is the NRS JSON (UBL 2.1 data model) built by
countries/ng/nrs/payload.py, and an invoice only counts once NRS has signed
it. Taxpayers reach NRS directly or through an accredited System Integrator
(SI) or Access Point Provider (APP); each route is a provider adapter under
countries/ng/providers/, all sharing countries/ng/nrs/.

Identifiers: the supplier's TIN (Company > Tax ID); the buyer's TIN, or its
CAC registration number (Customer > CAC RC Number, sent as "RC-<number>")
when it has no TIN. Both parties need an email address. Every line needs an
HSN code (goods, Item > HS Code, sent as hsn_code) or an ISIC code (services,
Item > SAC code field, sent as isic_code). Addresses carry the State
(Address > State, sent as NG-LA) and, when it is an NRS LGA code such as
NG-LA-IKJ, the LGA (Address > LGA).

VAT is 7.5 %. Categories used: S (standard), Z (zero-rated), E (exempt);
countries/ng/nrs/codes.py maps them to NRS ids. NRS has no out-of-scope
category.

Checked against the NRS API docs v1.1 (einvoice.nrs.gov.ng/docs) on 2 Dec
2026; still to be run against an MBS sandbox account before the first
customer goes live.
"""

from zinye_einvoice.core.standards import BaseProfile
from zinye_einvoice.countries.ng.nrs import codes as nrs_codes

# State (as typed on Address.state, lower-cased) -> ISO 3166-2:NG subdivision code
STATE_CODES = {
	"abia": "AB",
	"adamawa": "AD",
	"akwa ibom": "AK",
	"anambra": "AN",
	"bauchi": "BA",
	"bayelsa": "BY",
	"benue": "BE",
	"borno": "BO",
	"cross river": "CR",
	"delta": "DE",
	"ebonyi": "EB",
	"edo": "ED",
	"ekiti": "EK",
	"enugu": "EN",
	"federal capital territory": "FC",
	"gombe": "GO",
	"imo": "IM",
	"jigawa": "JI",
	"kaduna": "KD",
	"kano": "KN",
	"katsina": "KT",
	"kebbi": "KE",
	"kogi": "KO",
	"kwara": "KW",
	"lagos": "LA",
	"nasarawa": "NA",
	"niger": "NI",
	"ogun": "OG",
	"ondo": "ON",
	"osun": "OS",
	"oyo": "OY",
	"plateau": "PL",
	"rivers": "RI",
	"sokoto": "SO",
	"taraba": "TA",
	"yobe": "YO",
	"zamfara": "ZA",
}
STATE_ALIASES = {
	"fct": "FC",
	"abuja": "FC",
	"fct abuja": "FC",
	"abuja fct": "FC",
	"akwa-ibom": "AK",
	"nassarawa": "NA",
	"cross-river": "CR",
}

REGION_CODES = {**STATE_CODES, **STATE_ALIASES}

INVOICE_TYPE_CODES = {
	"invoice": nrs_codes.INVOICE_TYPE_INVOICE,
	"credit_note": nrs_codes.INVOICE_TYPE_CREDIT_NOTE,
	"debit_note": nrs_codes.INVOICE_TYPE_DEBIT_NOTE,
}

TAX_CATEGORY_LABELS = {
	"s - standard rated": "S",
	"standard rated": "S",
	"standard": "S",
	"s": "S",
	"z - zero rated": "Z",
	"zero rated": "Z",
	"z": "Z",
	"e - exempt from tax": "E",
	"exempt from tax": "E",
	"exempt": "E",
	"e": "E",
}


class NgProfile(BaseProfile):
	country_code = "NG"
	country_name = "Nigeria"
	standard = "nrs"
	authority_name = "Nigeria Revenue Service"
	authority_short = "NRS"
	provider_label = "NRS Integration (direct, SI or APP)"
	provider_short = "Provider"

	currency = "NGN"
	currency_decimals = 2
	endpoint_scheme = None  # not Peppol
	tax_id_label = "TIN"

	invoice_type_codes = INVOICE_TYPE_CODES
	# Nigerian tax law: a taxpayer keeps its records for six years.
	record_retention_years = 6

	tax_codes = tuple(nrs_codes.TAX_CATEGORY_IDS)
	tax_category_labels = TAX_CATEGORY_LABELS

	region_field = "state"
	region_codes = REGION_CODES
	region_required = True
	region_label = "State"
	# same as the rule every country had before profiles carried it
	address_required_fields = BaseProfile.address_required_fields + (
		("pincode", "Postal Code"),
		("email_id", "Email Address"),
		("phone", "Phone"),
	)
	lga_field = "custom_lga"

	# Purchase invoices arrive through NRS from the supplier; only sales are sent.
	sent_doctypes = ("Sales Invoice",)

	# Cleared (signed) is final; so are rejected and cancelled.
	final_reporting_statuses = ("reported", "rejected", "failed", "cancelled")

	def region_names(self):
		return [n.title() for n in STATE_CODES]

	def state_code(self, subdivision):
		"""'LA' -> 'NG-LA' (the form in the NRS schema examples)."""
		if not subdivision:
			return None
		return subdivision if subdivision.startswith("NG-") else f"NG-{subdivision}"

	# ---- invoice rules --------------------------------------------------
	def invoice_kind(self, doc):
		"""B2B, B2G or B2C: the invoice's NRS Invoice Kind, else B2C for a
		customer ticked Is B2C Customer, else B2C for a point-of-sale sale
		(POS Sales Invoice, or the invoice that consolidates POS Invoices) to
		a buyer with no TIN or CAC number, else B2B. NRS signs a B2C invoice
		with no buyer party (sandbox, 3 Dec 2026)."""
		import frappe

		kind = (doc.get("custom_nrs_invoice_kind") or "").strip().upper()
		if kind in nrs_codes.INVOICE_KINDS:
			return kind
		if not doc.get("customer"):
			return nrs_codes.DEFAULT_INVOICE_KIND
		row = (
			frappe.db.get_value(
				"Customer",
				doc.customer,
				["custom_is_b2c_customer", "tax_id", "custom_rc_number"],
				as_dict=True,
			)
			or {}
		)
		if row.get("custom_is_b2c_customer"):
			return "B2C"
		if (doc.get("is_pos") or doc.get("is_consolidated")) and not self.buyer_tin(
			row.get("tax_id"), row.get("custom_rc_number")
		):
			return "B2C"
		return nrs_codes.DEFAULT_INVOICE_KIND

	def buyer_tin(self, tax_id, rc_number):
		"""The buyer identifier NRS takes: the TIN, else 'RC-' + the CAC number."""
		tax_id = (tax_id or "").strip()
		if tax_id:
			return tax_id
		rc = (rc_number or "").strip().upper()
		if not rc:
			return None
		rc = rc[2:].lstrip(" -") if rc.startswith("RC") else rc
		return f"RC-{rc}"

	def line_classification(self, item):
		"""("hsn", code) for goods or ("isic", code) for services, from the
		line's own fields first, then the Item's; None when neither is set."""
		import frappe

		hs = (item.get("custom_hs_code_") or "").strip()
		isic = (item.get("custom_sac_code") or "").strip()
		if not (hs or isic) and item.get("item_code"):
			row = (
				frappe.db.get_value(
					"Item", item.item_code, ["custom_hs_code_", "custom_sac_code"], as_dict=True
				)
				or {}
			)
			hs = (row.get("custom_hs_code_") or "").strip()
			isic = (row.get("custom_sac_code") or "").strip()
		if hs:
			return "hsn", hs
		if isic:
			return "isic", isic
		return None

	def item_code_for_line(self, item):
		found = self.line_classification(item)
		return found[1] if found else None

	@staticmethod
	def _email(party_email, address_name):
		import frappe

		if party_email:
			return party_email
		if address_name:
			return frappe.db.get_value("Address", address_name, "email_id")
		return None

	def validate_document(self, doc):
		"""Everything NRS would reject for missing data, in one message."""
		import frappe
		from frappe import _

		if doc.get("doctype") == "Purchase Invoice":
			return  # purchase invoices are received through NRS, not sent

		problems = []
		company = frappe.db.get_value("Company", doc.company, ["tax_id", "email"], as_dict=True) or {}
		if not (company.get("tax_id") or "").strip():
			problems.append(_("Company {0} has no Tax ID (TIN).").format(doc.company))
		if not self._email(company.get("email"), doc.get("company_address")):
			problems.append(
				_("Company {0} needs an email (on the Company or its invoice address).").format(doc.company)
			)

		if self.invoice_kind(doc) != "B2C":
			row = (
				frappe.db.get_value(
					"Customer", doc.customer, ["tax_id", "custom_rc_number", "email_id"], as_dict=True
				)
				or {}
			)
			tin = self.buyer_tin(row.get("tax_id"), row.get("custom_rc_number"))
			if not tin:
				problems.append(
					_(
						"Customer {0} needs a Tax ID (TIN) or a CAC RC Number for a B2B or B2G invoice."
					).format(doc.customer)
				)
			elif len(tin) < 5:
				problems.append(_("Customer {0}'s Tax ID {1} is too short.").format(doc.customer, tin))
			if not self._email(row.get("email_id"), doc.get("customer_address")):
				problems.append(
					_("Customer {0} needs an email (on the Customer or its invoice address).").format(
						doc.customer
					)
				)

		missing = [
			item.get("item_code") or item.get("item_name") or str(idx)
			for idx, item in enumerate(doc.get("items") or [], start=1)
			if not self.item_code_for_line(item)
		]
		if missing:
			problems.append(
				_("These items need an HS Code (goods) or an ISIC code in SAC code (services): {0}.").format(
					", ".join(missing)
				)
			)

		from zinye_einvoice.countries.ng.nrs.vat import STANDARD_VAT_RATE, rate_problems

		wrong = rate_problems(doc, self)
		if wrong:
			problems.append(
				_(
					"Standard-rated VAT in Nigeria is {0}%. Fix the Sales Taxes template (or Item Tax "
					"Template) so its VAT row is {0}%, then try again. Lines at another rate: {1}."
				).format(
					STANDARD_VAT_RATE,
					", ".join(f"{label} ({rate:g}%)" for label, rate in wrong),
				)
			)

		if problems:
			frappe.throw("<br>".join(problems), title=_("Not ready for NRS"))

	def install(self):
		from zinye_einvoice.countries.ng import print_format

		print_format.install()

	def requires_party_address(self, doc):
		"""A B2C receipt names no buyer address."""
		return self.invoice_kind(doc) != "B2C"

	def ui_labels(self):
		labels = super().ui_labels()
		labels["standard"] = "NRS MBS"
		return labels
