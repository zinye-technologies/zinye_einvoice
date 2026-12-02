"""Access tokens used to be copied to E-Invoice Settings.last_access_token in
plain text, readable by every role with read access. Tokens now live only in
Redis. Removing the field from the doctype does not drop the column, so drop
it here and the old tokens with it."""

import frappe

TABLE = "tabE-Invoice Settings"


def execute():
	if frappe.db.has_column("E-Invoice Settings", "last_access_token"):
		frappe.db.sql_ddl(f"alter table `{TABLE}` drop column `last_access_token`")
