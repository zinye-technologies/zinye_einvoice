// Shared UI helpers for Sales Invoice and Purchase Invoice forms.
//
// Labels that differ per country (the tax authority's short name, what the
// provider is called) come from the company's country profile through one
// whitelisted call, cached per company for the session.

window.einvoice_labels_cache = window.einvoice_labels_cache || {};

function einvoice_ui_labels(company) {
    const cache = window.einvoice_labels_cache;
    if (cache[company]) {
        return Promise.resolve(cache[company]);
    }
    return frappe
        .call({
            method: "zinye_einvoice.core.registry.get_ui_labels",
            args: { company: company },
        })
        .then((r) => {
            cache[company] = r.message || {};
            return cache[company];
        })
        .catch(() => ({}));
}

// Status corner ribbon, drawn into the HTML field
// custom_einvoice_status_notification. A CSS ribbon: identical size and
// position for every status, right-aligned in its own column and clipped to
// a fixed box so it never overlaps the sidebar.
function einvoice_render_status_ribbon(frm) {
    const field = "custom_einvoice_status_notification";
    if (!frm.get_field(field)) {
        return;
    }
    einvoice_ui_labels(frm.doc.company).then((labels) => {
        const authority = labels.authority || "Tax Authority";
        const provider = labels.provider_short || "Provider";
        const einvoice = (frm.doc.custom_einvoice_status || "").toUpperCase();
        const reporting = (frm.doc.custom_reporting_status || "").toUpperCase();

        // label, ribbon colour
        let ribbon = null;
        if (einvoice === "QUEUED" || einvoice === "SENDING") {
            ribbon = [einvoice === "QUEUED" ? "Queued" : "Sending", "#8A8F94"];
        } else if (einvoice === "RETRYING") {
            ribbon = ["Retrying", "#F29D1C"];
        } else if (einvoice === "FAILED") {
            ribbon = ["Send Failed", "#E0232E"];
        } else if (reporting === "FAILED" || reporting === "REJECTED") {
            ribbon = [reporting === "REJECTED" ? authority + " Rejected" : authority + " Failed", "#E0232E"];
        } else if (einvoice === "SUCCESS" && reporting === "REPORTED") {
            ribbon = [authority + " Reported", "#23B33A"];
        } else if (einvoice === "SUCCESS" && reporting === "DELIVERED") {
            ribbon = ["Delivered", "#23B33A"];
        } else if (einvoice === "SUCCESS" && reporting === "PENDING") {
            ribbon = [authority + " Pending", "#F29D1C"];
        } else if (einvoice === "SUCCESS" && reporting === "NOT REPORTED") {
            ribbon = ["Not Reported", "#8A8F94"];
        } else if (einvoice === "SUCCESS") {
            ribbon = ["Sent to " + provider, "#2F6FD6"];
        }

        let html = " ";
        if (ribbon) {
            const [label, color] = ribbon;
            html =
                '<div style="display:flex;justify-content:flex-end">' +
                '<div style="position:relative;width:150px;height:150px;overflow:hidden;pointer-events:none">' +
                '<div style="position:absolute;top:34px;right:-52px;width:230px;transform:rotate(45deg);' +
                "background:" + color + ";color:#ffffff;font-weight:700;font-size:15px;letter-spacing:0.3px;" +
                'text-align:center;line-height:34px;box-shadow:0 2px 4px rgba(0,0,0,0.25);">' +
                frappe.utils.escape_html(label) +
                "</div>" +
                "</div></div>";
        }
        frm.set_df_property(field, "options", html);
        frm.refresh_field(field);
    });
}

// Send Invoice button: never sent, failed or waiting for a retry, or the tax
// authority turned the provider's document down (a new one is sent).
// Queued / Sending invoices are already on their way.
function einvoice_can_send(frm) {
    if (frm.doc.docstatus !== 1) {
        return false;
    }
    const status = frm.doc.custom_einvoice_status || "";
    const reporting = (frm.doc.custom_reporting_status || "").toLowerCase();
    return (
        ["", "Not Submitted", "Failed", "Retrying"].includes(status) ||
        (status === "Success" && ["failed", "rejected"].includes(reporting))
    );
}

// Shown under the status ribbon while a send is retrying or after it failed.
function einvoice_show_send_error(frm) {
    const status = frm.doc.custom_einvoice_status;
    if (!["Failed", "Retrying"].includes(status) || !frm.doc.custom_einvoice_last_error) {
        return;
    }
    let text = __("E-Invoice send failed: {0}", [frm.doc.custom_einvoice_last_error]);
    if (status === "Retrying" && frm.doc.custom_einvoice_next_retry) {
        text = __("E-Invoice send will be retried at {0}. Last error: {1}", [
            frappe.datetime.str_to_user(frm.doc.custom_einvoice_next_retry),
            frm.doc.custom_einvoice_last_error,
        ]);
    }
    frm.dashboard.set_headline_alert(
        frappe.utils.escape_html(text),
        status === "Failed" ? "red" : "orange"
    );
}

