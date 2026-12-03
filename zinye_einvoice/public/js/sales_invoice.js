frappe.ui.form.on("Sales Invoice", {
    refresh(frm) {

        frm.clear_custom_buttons();
        if (
            frm.doc.docstatus === 1 &&
            einvoice_can_send(frm)
        ) {

            frm.add_custom_button(
                __("Send Invoice"),
                () => {

                    frm.call({
                        method: "zinye_einvoice.core.submit_sales.send_einvoice",
                        args: {
                            invoice_name: frm.doc.name
                        },
                        freeze: true,
                        freeze_message: __("Queueing E-Invoice..."),
                        callback(r) {
                            if (!r.exc) {
                                frappe.show_alert({ message: __("E-Invoice queued. It is sent in the background."), indicator: "blue" });
                                frm.reload_doc();
                            }
                        }
                    });

                },
                __("E-Invoice")
            );
        }
    }
});
frappe.ui.form.on("Sales Invoice", {
    refresh: function (frm) {
        if (!frm.doc.__islocal && frm.doc.custom_einvoice_status === "Success") {

            // Hide Get Document Status once reported
            // const is_reported = (frm.doc.custom_reporting_status || "").toLowerCase() === "reported";
            const is_reported = ["reported", "rejected", "delivered"].includes(
                (frm.doc.custom_reporting_status || "").toLowerCase()
            );
            if (!is_reported) {
                frm.add_custom_button(__('Get Document Status'), function () {
                    frappe.call({
                        method: "zinye_einvoice.core.verify_token.get_document_status",
                        args: {
                            invoice_name: frm.doc.name
                        },
                        freeze: true,
                        freeze_message: __("Checking Document Status..."),
                        callback: function (r) {
                            if (r.message) {
                                const envelope = r.message;
                                const httpStatus =
                                    envelope && typeof envelope === "object" && "http_status" in envelope
                                        ? envelope.http_status
                                        : undefined;
                                const res =
                                    envelope && typeof envelope === "object" && "response" in envelope
                                        ? envelope.response
                                        : envelope;
                                const isArray = Array.isArray(res);
                                const isObject = res && typeof res === "object" && !isArray;
                                const primary = isArray ? (res[res.length - 1] || {}) : (isObject ? res : {});
                                const nested = (primary && typeof primary === "object" && primary.data && typeof primary.data === "object")
                                    ? primary.data
                                    : {};

                                const documentId = nested.id ?? primary.id ?? primary.uuid ?? "-";

                                // API call result, shown as before (e.g. "success")
                                const status = primary.status ?? nested.status ?? "-";

                                // Normalised by each ASP's adapter on the server: pending / reported / rejected / failed
                                const STATUS_TEXT = { 1: "pending", 2: "reported", 3: "rejected", 4: "failed" };
                                const reportingStatus =
                                    envelope.reporting_status ?? nested.reporting_status ?? primary.reporting_status ??
                                    STATUS_TEXT[primary.status] ?? frm.doc.custom_reporting_status ?? "-";
                                const reporting = String(reportingStatus).toLowerCase();

                                const rawJson = frappe.utils.escape_html(JSON.stringify(res, null, 2));

                                const isHttpSuccess =
                                    typeof httpStatus === "number" && httpStatus >= 200 && httpStatus < 300;
                                const indicator = !isHttpSuccess || ["rejected", "failed"].includes(reporting)
                                    ? "red"
                                    : (["reported", "delivered"].includes(reporting) ? "green" : "orange");

                                const html = `
                                    <p><b>HTTP Status:</b> ${frappe.utils.escape_html(String(httpStatus ?? "-"))}</p>
                                    <p><b>Document ID:</b> ${frappe.utils.escape_html(String(documentId))}</p>
                                    <p><b>Status:</b> ${frappe.utils.escape_html(String(status))}</p>
                                    <p><b>Reporting Status:</b> ${frappe.utils.escape_html(String(reportingStatus))}</p>
                                    <p style="margin-top:12px;"><b>Response</b></p>
                                    <pre style="white-space:pre-wrap;background:#f6f8fa;padding:12px;border-radius:6px;max-height:400px;overflow:auto;font-size:12px;">${rawJson}</pre>
                                `;

                                frappe.msgprint({
                                    title: __("Document Status"),
                                    message: html,
                                    indicator: indicator,
                                    wide: true
                                });

                                frm.reload_doc();
                            }
                        }
                    });
                });
            }

            // Hide XML / PDF buttons if already attached
            const attachments = (frm.get_docinfo() && frm.get_docinfo().attachments) || [];
            const is_rejected = (frm.doc.custom_reporting_status || "").toLowerCase() === "rejected";
            const has_ext = (ext) => attachments.some(a =>
                ((a.file_name || a.file_url || "").toLowerCase()).endsWith(ext)
            );
            const has_xml = has_ext(".xml");
            const has_pdf = has_ext(".pdf");

            if (!has_xml && !is_rejected) {
                frm.add_custom_button(__('XML'), function () {
                    frappe.call({
                        method: "zinye_einvoice.core.attach.get_document_xml",
                        args: {
                            doctype: "Sales Invoice",
                            invoice_name: frm.doc.name
                        },
                        freeze: true,
                        freeze_message: __("Fetching Document XML..."),
                        callback: function (r) {
                            if (r.message && r.message.file_url) {
                                frappe.msgprint({
                                    title: __("Document XML"),
                                    message: `<p>XML fetched and attached to this invoice.</p><p><a href="${r.message.file_url}" target="_blank">${__("Open XML")}</a></p>`,
                                    indicator: "green"
                                });
                                frm.reload_doc();
                            }
                        }
                    });
                }, __('Get Document'));
            }

            if (!has_pdf && !is_rejected) {
                frm.add_custom_button(__('PDF'), function () {
                    frappe.call({
                        method: "zinye_einvoice.core.attach.get_document_pdf",
                        args: {
                            doctype: "Sales Invoice",
                            invoice_name: frm.doc.name
                        },
                        freeze: true,
                        freeze_message: __("Fetching Document PDF..."),
                        callback: function (r) {
                            if (r.message && r.message.file_url) {
                                frappe.msgprint({
                                    title: __("Document PDF"),
                                    message: `<p>PDF fetched and attached to this invoice.</p><p><a href="${r.message.file_url}" target="_blank">${__("Open PDF")}</a></p>`,
                                    indicator: "green"
                                });
                                frm.reload_doc();
                            }
                        }
                    });
                }, __('Get Document'));
            }
        }
    }
});

frappe.ui.form.on("Sales Invoice", {
    refresh(frm) {
        toggle_return_against_field(frm);
    },

    company(frm) {
        toggle_return_against_field(frm);
    },

    is_return(frm) {
        toggle_return_against_field(frm);
    }
});

function toggle_return_against_field(frm) {
    if (!frm.doc.company) {
        frm.set_df_property("custom_return_against_for_einvoice", "hidden", 1);
        return;
    }

    frappe.xcall(
        "zinye_einvoice.core.provider_settings.allows_credit_note_without_original",
        { company: frm.doc.company }
    ).then((allowed) => {
        const show_field = frm.doc.is_return == 1 && Boolean(allowed);

        frm.set_df_property(
            "custom_return_against_for_einvoice",
            "hidden",
            !show_field
        );
    });
}
// Nigeria (NRS): after-clearance actions. Shown only on invoices NRS has signed.
frappe.ui.form.on("Sales Invoice", {
    refresh(frm) {
        const cleared =
            frm.doc.docstatus === 1 &&
            frm.doc.custom_nrs_irn &&
            (frm.doc.custom_reporting_status || "").toLowerCase() === "reported";
        if (!cleared) return;

        const run = (method, message) =>
            frm.call({
                method: method,
                args: { invoice_name: frm.doc.name },
                freeze: true,
                callback(r) {
                    if (!r.exc) {
                        frappe.show_alert({ message: message, indicator: "green" });
                        frm.reload_doc();
                    }
                },
            });

        frm.add_custom_button(
            frm.doc.custom_nrs_transmitted ? __("Transmit to Buyer Again") : __("Transmit to Buyer"),
            () => run("zinye_einvoice.countries.ng.nrs.client.transmit_to_buyer", __("Sent to the buyer through NRS.")),
            __("NRS")
        );
        frm.add_custom_button(
            __("Update NRS Payment Status"),
            () => run("zinye_einvoice.countries.ng.nrs.payments.update_nrs_payment_status", __("NRS payment status updated.")),
            __("NRS")
        );
        frm.add_custom_button(
            __("Regenerate QR"),
            () => run("zinye_einvoice.countries.ng.nrs.client.regenerate_qr", __("QR code rebuilt.")),
            __("NRS")
        );
    },
});
