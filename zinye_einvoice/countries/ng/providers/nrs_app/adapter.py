"""An accredited Access Point Provider (APP) or System Integrator (SI) that
exposes the NRS API unchanged.

Most Nigerian APPs and SIs take the NRS invoice JSON as it is and forward it
to MBS; they issue the taxpayer their own API credentials and base URL. This
adapter covers any partner of that kind: the document, IRN, QR and the
validate -> sign flow are the shared ones in countries/ng/nrs/, and only
the URL and credentials come from the partner.

A partner whose API differs (other header names, a path prefix, a token
login) gets its own small folder that subclasses this class and overrides
API_KEY_HEADER / API_SECRET_HEADER / PATH_PREFIX or get_auth_headers.

E-Invoice Settings: Auth Type "api_key", the partner's API Key and API
Secret and Base URL, and the Business ID, Service ID, Public Key and
Certificate the partner gives you for your business.
"""

import frappe
from frappe import _

from zinye_einvoice.countries.ng.nrs.client import NrsApiAdapter


class NrsAccessPointAdapter(NrsApiAdapter):
	PROVIDER_NAME = "Access Point Provider"
	API_KEY_HEADER = "x-api-key"
	API_SECRET_HEADER = "x-api-secret"

	def get_auth_headers(self, extra=None):
		key = self._password("api_key")
		secret = self._password("api_secret")
		if not key:
			frappe.throw(
				_("Enter the API Key your Access Point Provider issued on E-Invoice Settings {0}.").format(
					self.settings.name
				)
			)
		headers = {self.API_KEY_HEADER: key}
		if secret and self.API_SECRET_HEADER:
			headers[self.API_SECRET_HEADER] = secret
		headers.update(extra or {})
		return headers
