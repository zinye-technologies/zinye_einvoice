app_name = "zinye_einvoice"
app_title = "Zinye E-Invoice"
app_publisher = "Zinye Technologies"
app_description = "Multi-country e-invoicing for ERPNext on Zinye Cloud"
app_email = "obinna@zinye.com"
app_license = "mit"
required_apps = ["erpnext"]


# Tile on the /desk apps screen (Desktop Settings in "Apps" mode). Sites using the
# Desktop Icon grid get their icon from desktop_icon/ instead.
add_to_apps_screen = [
    {
        "name": app_name,
        "logo": "/assets/zinye_einvoice/images/zinye_einvoice.png",
        "title": "E-Invoice",
        "route": "/desk/e-invoice",
        "has_permission": "zinye_einvoice.permissions.check_app_permission",
    }
]

# =====================================================================
# COUNTRIES
# =====================================================================
# One entry per country the app supports. The key is the country name
# exactly as it appears on Company > Country. The value is the profile
# class for that country: countries/<cc>/profile.py, which holds the
# national rules (Peppol identifier scheme, tax-ID rule, tax categories,
# region codes, currency decimals, customization IDs, labels for the UI).
#
# When a Company has this country, the app loads this profile and every
# provider adapter for that Company receives it as self.profile.
#
# To add a country:
#   1. write countries/<cc>/profile.py (subclass PintProfile or EN16931Profile)
#   2. add countries/<cc>/fixtures/custom_field.json for its own fields
#   3. add one line here
#   4. add an empty "<CC>": {} block under einvoice_providers below
#   5. bench --site <site> migrate   (installs the country fields for
#      every country that has a Company, and refreshes the dropdowns)
einvoice_countries = {
    "United Arab Emirates": "zinye_einvoice.countries.ae.profile.AeProfile",
    "Oman": "zinye_einvoice.countries.om.profile.OmProfile",
    "Belgium": "zinye_einvoice.countries.be.profile.BeProfile",
    "Nigeria": "zinye_einvoice.countries.ng.profile.NgProfile",
}


# =====================================================================
# PROVIDERS  (ASPs / Peppol access points / accredited platforms)
# =====================================================================
# Grouped by ISO country code. Inside each country: the provider name
# exactly as it must appear in the dropdowns (Company > E-Invoice
# Provider and E-Invoice Settings > Provider) -> the adapter
# class that talks to that provider's API.
#
# A provider is selectable only if it is listed here; Company and
# Provider Settings refuse any other name. The dropdowns are extended
# automatically with every name below on bench migrate; nothing has to
# be edited in the DocType or the Custom Field.
#
# A provider accredited in more than one country gets its own folder in
# each (countries/ae/providers/flick/, countries/om/providers/flick/).
# A country folder never imports from another country.
#
# To add a provider:
#   1. write countries/<cc>/providers/<name>/adapter.py
#      (class subclassing zinye_einvoice.core.base.BaseAdapter)
#   2. add one line under its country here
#   3. bench --site <site> clear-cache && bench --site <site> migrate,
#      then restart the workers (hooks are cached in Redis)
einvoice_providers = {
    "AE": {
        "Flick Network L.L.C": "zinye_einvoice.countries.ae.providers.flick.adapter.FlickAdapter",
        "Marmin AI Software Design LLC": "zinye_einvoice.countries.ae.providers.marmin.adapter.MarminAdapter",
        "Suntech Business Solutions DMCC": "zinye_einvoice.countries.ae.providers.suntech.adapter.SuntechAdapter",
        # "Fynamics Techno Solutions FZCO": "zinye_einvoice.countries.ae.providers.fynamics.adapter.FynamicsAdapter",
        "A-Cube": "zinye_einvoice.countries.ae.providers.acube.adapter.ACubeAdapter",
        "KGRN Chartered Accountants": "zinye_einvoice.countries.ae.providers.kgrn.adapter.KgrnAdapter",
    },
    "OM": {
        # Oman-accredited providers, each in its own Oman folder:
        "Flick Network L.L.C": "zinye_einvoice.countries.om.providers.flick.adapter.FlickAdapter",
    },
    "BE": {
        # Peppol access points for Belgium:
        # "Access Point Name": "zinye_einvoice.countries.be.providers.<name>.adapter.<Name>Adapter",
        "A-Cube": "zinye_einvoice.countries.be.providers.acube.adapter.ACubeAdapter",
    
    },
    "NG": {
        # Nigeria clears invoices on the NRS Merchant Buyer Solution. NRS is itself
        # one of the access points; other accredited SIs / APPs send the same NRS
        # JSON (countries/ng/nrs/) and are added as more adapters on NrsApiAdapter.
        "NRS MBS (direct)": "zinye_einvoice.countries.ng.providers.nrs_mbs.adapter.NrsMbsAdapter",
    },
}


# Print formats: {{ nrs_qr_image(doc) }} renders a Nigerian invoice's QR code.
jinja = {
    "methods": ["zinye_einvoice.countries.ng.nrs.qr.nrs_qr_image"],
}


# =====================================================================
# Install / migrate
# =====================================================================
# core/setup.py installs the country fields for every country that has a
# Company and appends every registered provider name to the dropdowns.
after_install = "zinye_einvoice.core.setup.after_install"

# First-run setup wizard: an "E-Invoicing" slide, then the Set Up
# E-Invoicing page offered on the desk (core/onboarding.py).
setup_wizard_requires = "assets/zinye_einvoice/js/setup_wizard.js"
setup_wizard_complete = "zinye_einvoice.core.onboarding.setup_wizard_complete"
boot_session = "zinye_einvoice.core.onboarding.boot_session"
app_include_js = ["/assets/zinye_einvoice/js/einvoice_desk.js"]
after_migrate = "zinye_einvoice.core.setup.after_migrate"


# =====================================================================
# Client scripts
# =====================================================================
doctype_js = {
    "Sales Invoice": [
        "public/js/einvoice_common.js",
        "public/js/sales_invoice.js",
        "public/js/tooltip.js",
        "public/js/badge_sales.js",
        
    ],
    "Purchase Invoice": [
        "public/js/einvoice_common.js",
        "public/js/purchase.js",
        "public/js/tooltip_pos.js",
        "public/js/badges_purchase.js",
    ],
    "E-Invoice Settings": "public/js/e_invoice_settings.js",
    "Supplier": "public/js/marmin_party.js",
    "Company": "public/js/company.js",
}
doctype_list_js = {
    "Sales Invoice": "public/js/bulk_submit.js",
    "Purchase Invoice": "public/js/bulk_submit_pur.js",
}


# =====================================================================
# Document events
# =====================================================================
doc_events = {
    # Keep e-invoice records for the country's retention period (core/retention.py)
    "File": {"on_trash": "zinye_einvoice.core.retention.file_on_trash"},
    "E-Invoice Success Log": {"on_trash": "zinye_einvoice.core.retention.success_log_on_trash"},
    "Company": {
        # country fields for a Company made after install (setup wizard)
        "on_update": "zinye_einvoice.core.setup.company_on_update",
    },
    "Sales Invoice": {
        # skips ERPNext's returned-items check only for flagged credit notes
        "before_validate": "zinye_einvoice.core.return_validation.before_validate",
        "on_submit": [
            "zinye_einvoice.core.send.queue_invoice",
            # Nigeria: a credit note changes what is owed on the original invoice
            "zinye_einvoice.countries.ng.nrs.payments.credit_note_changed",
        ],
        "before_submit": "zinye_einvoice.core.validation.validate_accredited_service_provider",
        "before_cancel": "zinye_einvoice.core.validation.block_cancel_if_reported",
        # Nigeria: a credit note changes what is owed on the original invoice
        "on_cancel": "zinye_einvoice.countries.ng.nrs.payments.credit_note_changed",
    },
    "Payment Entry": {
        # Nigeria: keep the NRS payment status (PENDING / PARTIAL / PAID) of
        # cleared invoices in step; does nothing on sites without NRS fields
        "on_submit": "zinye_einvoice.countries.ng.nrs.payments.payment_entry_changed",
        "on_cancel": "zinye_einvoice.countries.ng.nrs.payments.payment_entry_changed",
    },
    "Journal Entry": {
        "on_submit": "zinye_einvoice.countries.ng.nrs.payments.journal_entry_changed",
        "on_cancel": "zinye_einvoice.countries.ng.nrs.payments.journal_entry_changed",
    },
    "Purchase Invoice": {
        "on_submit": "zinye_einvoice.core.send.queue_invoice",
        "before_submit": "zinye_einvoice.core.validation.validate_accredited_service_provider",
        "before_cancel": "zinye_einvoice.core.validation.block_cancel_if_reported",
    },
}


# =====================================================================
# Fixtures: the shared (country-neutral) custom fields.
# Country-specific fields live in countries/<cc>/fixtures and are
# installed by core/setup.py, not by this list.
# =====================================================================
fixtures = [
    {"dt": "Custom Field", "filters": [["module", "=", "E-Invoice"]]},
]


# =====================================================================
# Scheduler
# =====================================================================
scheduler_events = {
    "cron": {
        "* * * * *": [
            "zinye_einvoice.core.webhook.update_webhook_logs",
            "zinye_einvoice.core.send.retry_due_invoices",
        ],
        "*/5 * * * *": [
            "zinye_einvoice.core.status_sync.sync_pending_invoices",
        ],
        # provider jobs (einvoice_scheduled_jobs below), only where the provider is used
        "17 * * * *": [
            "zinye_einvoice.core.scheduler.run_hourly",
        ],
    }
}

# Provider jobs run by core/scheduler.py only on sites with an enabled
# E-Invoice Settings row for that provider.
einvoice_scheduled_jobs = {
    "hourly": {
        "KGRN Chartered Accountants": "zinye_einvoice.countries.ae.providers.kgrn.adapter.pull_incoming_scheduled",
        # payments that reached an invoice without a Payment Entry (reconciliation etc.)
        "NRS MBS": "zinye_einvoice.countries.ng.nrs.payments.sweep_payment_statuses",
    },
}
