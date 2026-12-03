"""NRS Merchant Buyer Solution, direct.

For a taxpayer that integrates with MBS itself, using the API key and secret
from its own MBS dashboard; and the adapter Zinye would use if it becomes an
accredited System Integrator. NRS announces on einvoice.nrs.gov.ng that
self-integrating taxpayers can report directly with their own API keys.

E-Invoice Settings: Auth Type "api_key", API Key and API Secret from the MBS
dashboard, Base URL of the MBS environment, and the Nigerian fields
(Business ID, Service ID, Public Key, Certificate).

Where each value is on the MBS portal (einvoice.nrs.gov.ng, My Account >
API Integration): Base URL (https://sandbox.einvoice.nrs.gov.ng for the
sandbox), Business ID, API Key, Client secret (our API Secret), and the IRN
Template, whose middle part is the 8-character Service ID. Public Key and
Certificate come from the crypto_keys.txt under Manage Cryptographic Keys.
"""

import frappe
from frappe import _

from zinye_einvoice.countries.ng.nrs.client import NrsApiAdapter

API_KEY_HEADER = "x-api-key"  # NRS docs, Authentication
API_SECRET_HEADER = "x-api-secret"


class NrsMbsAdapter(NrsApiAdapter):
	PROVIDER_NAME = "NRS MBS"
	AUTH_TYPE = "api_key"
	# MBS portal, My Account > API Integration, in test and production mode
	BASE_URLS = {  # noqa: RUF012
		"Sandbox": "https://sandbox.einvoice.nrs.gov.ng",
		"Pre-Production": "https://sandbox.einvoice.nrs.gov.ng",
		"Production": "https://einvoice1.nrs.gov.ng",
	}

	# Set Up E-Invoicing page (core/onboarding.py): the Nigerian fields asked
	# after the API key and secret. Each is stored for the Environment chosen
	# there, since MBS test mode and production mode have their own values.
	SETUP_FIELDS = (
		{
			"fieldname": "custom_nrs_business_id",
			"label": "NRS Business ID",
			"fieldtype": "Data",
			"reqd": 1,
			"description": "MBS portal > My Account > API Integration, in the same mode (test or production) as the Environment.",
		},
		{
			"fieldname": "custom_nrs_service_id",
			"label": "NRS Service ID",
			"fieldtype": "Data",
			"reqd": 1,
			"description": "The 8 characters in the middle of the IRN template shown in that mode, e.g. INV001-<b>B0B17AB7</b>-20260101.",
		},
		{
			"fieldname": "custom_nrs_public_key",
			"label": "Contents of crypto_keys.txt",
			"fieldtype": "Small Text",
			"secret": 1,
			"reqd": 1,
			"description": "MBS portal > Manage Cryptographic Keys > download, then paste the whole file here. "
			"Use the keys generated in the same mode (test or production) as the Environment.",
		},
	)
	SETUP_NOTES = (
		"NRS only accepts API calls from whitelisted server IP addresses. In the MBS portal, open "
		"My Account > API Integration and add this server's IP before you test the connection. "
		"Point-of-sale sales to buyers without a TIN are sent as B2C: with POS set to create Sales "
		"Invoices each sale gets its own IRN; with POS Invoices, the invoice made at POS closing is "
		"sent as one B2C invoice."
	)

	def get_auth_headers(self, extra=None):
		key = self._password("api_key")
		secret = self._password("api_secret")
		if not key or not secret:
			frappe.throw(
				_(
					"Enter the API Key and API Secret from the NRS MBS dashboard on E-Invoice Settings {0}."
				).format(self.settings.name)
			)
		headers = {API_KEY_HEADER: key, API_SECRET_HEADER: secret}
		headers.update(extra or {})
		return headers
