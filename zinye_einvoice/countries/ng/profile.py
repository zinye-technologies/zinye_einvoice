"""Nigeria: NRS Merchant Buyer Solution (MBS), pre-clearance for B2B and B2G.

Not Peppol: the document is the NRS JSON (UBL 2.1 data model) built by
countries/ng/nrs/payload.py, and an invoice only counts once NRS has signed
it. Taxpayers reach NRS directly or through an accredited System Integrator
(SI) or Access Point Provider (APP); each route is a provider adapter under
countries/ng/providers/, all sharing countries/ng/nrs/.

Identifiers: the supplier's TIN (Company > Tax ID); the buyer's TIN, or its
CAC registration number (Customer > CAC RC Number, sent as "RC-<number>")
when it has no TIN. Every line needs an HSN code (goods, Item > HS Code) or
an ISIC code (services, Item > SAC code field). Addresses carry the State
(Address > State) and the LGA (Address > LGA).

VAT is 7.5 %. Categories used: S (standard), Z (zero-rated), E (exempt),
O (not subject to VAT); countries/ng/nrs/codes.py maps them to NRS ids.

STATUS: built from secondary sources; the constants marked (verify) in
nrs/codes.py and the state/LGA format must be checked against the NRS API
docs with a sandbox account before the first customer goes live.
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
	"o - not subject to vat": "O",
	"not subject to vat": "O",
	"out of scope": "O",
	"o": "O",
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

	invoice_type_codes = INVOICE_TYPE_CODES

	tax_codes = tuple(nrs_codes.TAX_CATEGORY_IDS)
	tax_category_labels = TAX_CATEGORY_LABELS

	region_field = "state"
	region_codes = REGION_CODES
	region_required = True
	lga_field = "custom_lga"

	# Purchase invoices arrive through NRS from the supplier; only sales are sent.
	sent_doctypes = ("Sales Invoice",)

	# Cleared (signed) is final; so are rejected and cancelled.
	final_reporting_statuses = ("reported", "rejected", "failed", "cancelled")

	def region_names(self):
		return [n.title() for n in STATE_CODES]

	def state_code(self, subdivision):
		"""'LA' -> 'NG-LA' (the form sent to NRS; verify)."""
		if not subdivision:
			return None
		return subdivision if subdivision.startswith("NG-") else f"NG-{subdivision}"

	# ---- invoice rules --------------------------------------------------
	def invoice_kind(self, doc):
		"""B2B, B2G or B2C: the invoice's NRS Invoice Kind, else B2C for a
		customer ticked Is B2C Customer, else B2B."""
		import frappe

		kind = (doc.get("custom_nrs_invoice_kind") or "").strip().upper()
		if kind in nrs_codes.INVOICE_KINDS:
			return kind
		if doc.get("customer") and frappe.db.get_value("Customer", doc.customer, "custom_is_b2c_customer"):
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

	def item_code_for_line(self, item):
		"""HSN code (goods) or ISIC code (services) for an invoice line; the
		line's own fields first, then the Item's."""
		import frappe

		code = (item.get("custom_hs_code_") or item.get("custom_sac_code") or "").strip()
		if not code and item.get("item_code"):
			row = frappe.db.get_value(
				"Item", item.item_code, ["custom_hs_code_", "custom_sac_code"], as_dict=True
			)
			if row:
				code = (row.get("custom_hs_code_") or row.get("custom_sac_code") or "").strip()
		return code or None

	def validate_document(self, doc):
		"""Everything NRS would reject for missing data, in one message."""
		import frappe
		from frappe import _

		if doc.get("doctype") == "Purchase Invoice":
			return  # purchase invoices are received through NRS, not sent

		problems = []
		if not (frappe.db.get_value("Company", doc.company, "tax_id") or "").strip():
			problems.append(_("Company {0} has no Tax ID (TIN).").format(doc.company))

		if self.invoice_kind(doc) != "B2C":
			row = (
				frappe.db.get_value("Customer", doc.customer, ["tax_id", "custom_rc_number"], as_dict=True)
				or {}
			)
			if not self.buyer_tin(row.get("tax_id"), row.get("custom_rc_number")):
				problems.append(
					_(
						"Customer {0} needs a Tax ID (TIN) or a CAC RC Number for a B2B or B2G invoice."
					).format(doc.customer)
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

		if problems:
			frappe.throw("<br>".join(problems), title=_("Not ready for NRS"))

	def requires_party_address(self, doc):
		"""A B2C receipt names no buyer address."""
		return self.invoice_kind(doc) != "B2C"

	def ui_labels(self):
		labels = super().ui_labels()
		labels["standard"] = "NRS MBS"
		return labels
