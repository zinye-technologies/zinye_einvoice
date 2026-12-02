// A slide in Frappe's first-run setup wizard (hooks.setup_wizard_requires).
// It only asks whether to set up e-invoicing: the provider keys need the
// Company the wizard is about to create, so they are entered right after,
// on the Set Up E-Invoicing page (core/onboarding.py).
frappe.provide("zinye_einvoice.setup");

frappe.setup.on("before_load", function () {
	frappe.setup.add_slide({
		name: "zinye_einvoice",
		title: __("E-Invoicing"),
		icon: "fa fa-file-text-o",
		fields: [
			{
				fieldname: "einvoice_enable",
				label: __("Set up e-invoicing for this company"),
				fieldtype: "Check",
				default: 1,
			},
			{
				fieldname: "einvoice_help",
				fieldtype: "HTML",
				options: `<p class="text-muted">${__(
					"Supported: United Arab Emirates, Oman, Belgium and Nigeria. Right after setup you will pick your provider, paste its sandbox keys, test the connection and switch it on. You can also do this later from the E-Invoice workspace."
				)}</p>`,
			},
		],
	});
});
