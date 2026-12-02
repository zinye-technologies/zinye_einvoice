"""NRS Merchant Buyer Solution, direct.

For a taxpayer that integrates with MBS itself, using the API key and secret
from its own MBS dashboard; and the adapter Zinye would use if it becomes an
accredited System Integrator. Whether NRS lets a taxpayer connect directly
in production (rather than through an SI or APP) is not confirmed; it does
work against the sandbox.

E-Invoice Settings: Auth Type "api_key", API Key and API Secret from the MBS
dashboard, Base URL of the MBS environment (sandbox or production), and the
Nigerian fields (Business ID, Service ID, Public Key, Certificate).
"""

import frappe
from frappe import _

from zinye_einvoice.countries.ng.nrs.client import NrsApiAdapter

API_KEY_HEADER = "x-api-key"  # (verify)
API_SECRET_HEADER = "x-api-secret"  # (verify)


class NrsMbsAdapter(NrsApiAdapter):
	PROVIDER_NAME = "NRS MBS"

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
