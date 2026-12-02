// Utility function to extend existing listview events
function extend_listview_event(doctype, event, callback) {

    if (!frappe.listview_settings[doctype]) {
        frappe.listview_settings[doctype] = {};
    }

    const old_event = frappe.listview_settings[doctype][event];

    frappe.listview_settings[doctype][event] = function (listview) {

        if (old_event) {
            old_event(listview);
        }

        callback(listview);
    };
}


// Extend Sales Invoice ListView
extend_listview_event("Purchase Invoice", "onload", function (listview) {

    console.log("E-Invoice Bulk Submission Script Loaded");

    listview.page.add_action_item(
        __("Send E-Invoices"),
        function () {

            const selected = listview.get_checked_items();

            if (!selected.length) {
                frappe.msgprint(__('Please select at least one Sales Invoice.'));
                return;
            }

            // Optional: require more than one invoice
            if (selected.length < 2) {
                frappe.msgprint(__('Please select more than one invoice.'));
                return;
            }

            let invoice_names = selected.map(d => d.name);

            frappe.call({
                method: "zinye_einvoice.core.send_purchase.bulk_send_invoices",
                args: {
                    invoices: invoice_names
                },
                freeze: true,
                freeze_message: __("Queueing e-invoices..."),

                callback: function (r) {

                    if (!r.message) {
                        frappe.msgprint(__('Server did not return a response.'));
                        return;
                    }

                    const section = (title, names) =>
                        names && names.length
                            ? "<b>" + title + "</b><br>" +
                              names.map((n) => frappe.utils.escape_html(n)).join("<br>") + "<br><br>"
                            : "";
                    const msg =
                        section(__("Queued for sending (statuses update as the provider answers):"), r.message.success) +
                        section(__("Skipped (already accepted, or e-invoicing is off for the company):"), r.message.skipped) +
                        section(__("Not queued:"), r.message.failed);

                    frappe.msgprint(msg || __("No invoices processed."));

                    // Refresh list
                    listview.refresh();

                    // Uncheck rows
                    listview.check_all(false);
                }
            });

        }
    );

    console.log('Custom "Send E-Invoices" action added.');
});