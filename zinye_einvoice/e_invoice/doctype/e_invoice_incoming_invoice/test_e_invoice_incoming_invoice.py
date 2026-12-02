# Copyright (c) 2026, erpgulf.com and Contributors
# See license.txt

# import frappe
try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase


# On IntegrationTestCase, the doctype test records and all
# link-field test record dependencies are recursively loaded
# Use these module variables to add/remove to/from that list
EXTRA_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]
# Company test records need a fully set-up ERPNext site (warehouse types,
# chart of accounts); these tests don't use them.
IGNORE_TEST_RECORD_DEPENDENCIES = ["Company"]
test_ignore = ["Company"]  # Frappe v15 name for the same thing



class IntegrationTestEInvoiceIncomingInvoice(IntegrationTestCase):
	"""
	Integration tests for EInvoiceIncomingInvoice.
	Use this class for testing interactions between multiple components.
	"""

	pass
