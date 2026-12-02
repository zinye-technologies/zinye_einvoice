frappe.ui.form.on("E-Invoice Settings", {
    company: function (frm) {
        set_provider_label(frm);
        apply_provider_defaults(frm);
    },

    provider: function (frm) {
        apply_provider_defaults(frm);
    },

    custom_environment: function (frm) {
        apply_provider_defaults(frm);
    },

    refresh: function (frm) {
        set_provider_label(frm);
        apply_provider_defaults(frm);
        frm.add_custom_button(__("Set Up E-Invoicing"), function () {
            frappe.route_options = { company: frm.doc.company };
            frappe.set_route("e-invoice-setup");
        });
        if (frm.is_new()) {
            return;
        }

        function show_json(title, response) {
            const pretty = JSON.stringify(response, null, 2);
            frappe.msgprint({
                title: __(title),
                message: `<pre style="white-space:pre-wrap;background:#f6f8fa;padding:12px;
                    border-radius:6px;max-height:400px;overflow:auto;font-size:12px;">${frappe.utils.escape_html(pretty)}</pre>`,
                wide: true
            });
        }

        frm.add_custom_button(__("Verify Token"), function () {
            frappe.call({
                method: "zinye_einvoice.core.verify_token.verify_auth",
                args: { company: frm.doc.company, provider_settings: frm.doc.name },
                freeze: true,
                freeze_message: __("Verifying..."),
                callback: function (r) {
                    show_json("Verify Result", r.message);
                    frm.reload_doc();
                }
            });
        }, __("E-Invoicing"));

        frm.add_custom_button(__("Get Participant Details"), function () {
            frappe.call({
                method: "zinye_einvoice.core.verify_token.get_participant_details",
                args: { company: frm.doc.company, provider_settings: frm.doc.name },
                freeze: true,
                freeze_message: __("Fetching..."),
                callback: function (r) {
                    show_json("Participant Details", r.message);
                }
            });
        }, __("E-Invoicing"));

        frm.add_custom_button(__("Subscribe Webhook"), function () {
            frappe.call({
                method: "zinye_einvoice.core.webhook.register_webhook",
                args: { company: frm.doc.company, provider_settings: frm.doc.name },
                freeze: true,
                freeze_message: __("Subscribing Webhook..."),
                callback: function (r) {
                    show_json("Webhook Subscribed", r.message);
                    frm.reload_doc();
                }
            });
        }, __("E-Invoicing"));

        frm.add_custom_button(__("Get Subscription"), function () {
            frappe.call({
                method: "zinye_einvoice.core.webhook.custom_get_subscription",
                args: { company: frm.doc.company, provider_settings: frm.doc.name },
                freeze: true,
                freeze_message: __("Fetching Subscription..."),
                callback: function (r) {
                    show_json("Webhook Subscription", r.message);
                }
            });
        }, __("E-Invoicing"));
        frm.add_custom_button(__("Delete Webhook"), function () {
            frappe.prompt(
                { fieldname: "uuid", fieldtype: "Data", label: __("Subscription UUID"), default: frm.doc.webhook_uuid, reqd: 1 },
                (v) => {
                    frappe.call({
                        method: "zinye_einvoice.core.webhook.delete_webhook",
                        args: { company: frm.doc.company, provider_settings: frm.doc.name, uuid: v.uuid },
                        freeze: true,
                        freeze_message: __("Deleting Webhook..."),
                        callback: function (r) {
                            show_json("Webhook Deleted", r.message);
                            frm.reload_doc();
                        }
                    });
                },
                __("Delete Webhook Subscription"),
                __("Delete")
            );
        }, __("E-Invoicing"));

        frm.add_custom_button(__("Webhook Logs"), function () {
            if (!frm.doc.webhook_uuid) {
                frappe.msgprint(__("Subscribe the webhook first."));
                return;
            }
            frappe.call({
                method: "zinye_einvoice.core.webhook.get_webhook_deliveries",
                args: { company: frm.doc.company, provider_settings: frm.doc.name },
                freeze: true,
                freeze_message: __("Fetching Webhook Logs..."),
                callback: function (r) {
                    show_json("Webhook Delivery Logs", r.message);
                }
            });
        }, __("E-Invoicing"));
    }
});

// The Provider field takes the country's wording (Accredited Service Provider
// in the UAE and Oman, Peppol Access Point in Belgium).
function set_provider_label(frm) {
    if (!frm.doc.company) {
        return;
    }
    frappe
        .xcall("zinye_einvoice.core.registry.get_ui_labels", { company: frm.doc.company })
        .then((labels) => {
            if (!labels) {
                return;
            }
            if (labels.provider_label) {
                frm.set_df_property("provider", "label", __(labels.provider_label));
            }
            if (labels.tax_id_label) {
                frm.set_df_property("trn", "label", __(labels.tax_id_label));
            }
            if (labels.uses_peppol === false) {
                frm.set_df_property("participant_id", "hidden", 1);
            }
        });
}

// The provider decides the Auth Type (which shows the right credential
// fields) and, where its adapter knows it, the Base URL for the Environment.
function apply_provider_defaults(frm) {
    if (!frm.doc.company || !frm.doc.provider) {
        return;
    }
    frappe
        .xcall("zinye_einvoice.core.registry.get_provider_defaults", {
            company: frm.doc.company,
            provider: frm.doc.provider,
            environment: frm.doc.custom_environment,
        })
        .then((defaults) => {
            if (!defaults) {
                return;
            }
            if (defaults.uses_webhooks !== undefined) {
                frm.toggle_display("webhook_tab", !!defaults.uses_webhooks);
            }
            if (defaults.auth_type && frm.doc.auth_type !== defaults.auth_type) {
                frm.set_value("auth_type", defaults.auth_type);
            }
            if (defaults.production_base_url && !frm.doc.base_url) {
                frm.set_value("base_url", defaults.production_base_url);
            }
            if (defaults.sandbox_base_url && !frm.doc.sandbox_base_url) {
                frm.set_value("sandbox_base_url", defaults.sandbox_base_url);
            }
            show_environment_intro(frm, defaults);
        });
}

// Say which set of keys this row uses right now, so nobody tests against
// production by accident (core/environments.py).
function show_environment_intro(frm, defaults) {
    const env = frm.doc.custom_environment || "Sandbox";
    const live = env === "Production";
    let text = live
        ? __("Environment is Production: invoices are reported for real with the keys in the Production section.")
        : __("Environment is {0}: invoices go to the sandbox with the keys in the Sandbox / Pre-Production section. Nothing is reported for real.", [__(env)]);
    if (defaults && defaults.requires_ip_whitelist) {
        text += " " + __("This provider only accepts calls from whitelisted server IPs: Set Up E-Invoicing shows this server's IP.");
    }
    frm.set_intro(text, live ? "orange" : "blue");
}
