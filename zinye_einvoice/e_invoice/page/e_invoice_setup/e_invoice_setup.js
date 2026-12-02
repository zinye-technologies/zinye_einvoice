// Set Up E-Invoicing: a guided, re-runnable setup for one company
// (server side: zinye_einvoice/core/onboarding.py).
//
// 1. Company, provider and environment
// 2. Keys and identity (the provider's own fields, TIN / Peppol ID)
// 3. Test the connection and go live (Use for Submission)

const API = "zinye_einvoice.core.onboarding.";

frappe.pages["e-invoice-setup"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Set Up E-Invoicing"),
		single_column: true,
	});
	wrapper.einvoice_setup = new EInvoiceSetup(page);
};

frappe.pages["e-invoice-setup"].on_page_show = function (wrapper) {
	const company = frappe.route_options && frappe.route_options.company;
	frappe.route_options = null;
	if (company && wrapper.einvoice_setup) {
		wrapper.einvoice_setup.start(company);
	}
};

class EInvoiceSetup {
	constructor(page) {
		this.page = page;
		this.$body = $(`<div class="einvoice-setup" style="max-width: 760px; margin: 0 auto;"></div>`).appendTo(
			page.body
		);
		this.state = {};
		this.start(frappe.defaults.get_user_default("Company"));
	}

	start(company) {
		this.state = { company: company || null, environment: "Sandbox" };
		frappe.xcall(API + "get_companies").then((companies) => {
			this.companies = companies || [];
			if (!this.state.company && this.companies.length === 1) {
				this.state.company = this.companies[0].name;
			}
			this.step_company();
		});
	}

	// ------------------------------------------------------------ layout helpers
	frame(step, title, intro) {
		this.$body.empty();
		const steps = [__("Company and provider"), __("Keys and identity"), __("Test and go live")];
		const dots = steps
			.map((label, i) => {
				const state = i + 1 < step ? "text-success" : i + 1 === step ? "text-primary" : "text-muted";
				return `<span class="${state}" style="margin-right: 18px;">${i + 1}. ${label}</span>`;
			})
			.join("");
		this.$body.append(`<div class="text-small" style="margin: 12px 0 20px;">${dots}</div>`);
		this.$body.append(`<h4>${title}</h4>`);
		if (intro) {
			this.$body.append(`<p class="text-muted">${intro}</p>`);
		}
		const $form = $(`<div></div>`).appendTo(this.$body);
		const $actions = $(`<div style="margin: 20px 0 40px; display: flex; gap: 8px;"></div>`).appendTo(this.$body);
		return { $form, $actions };
	}

	button(label, $actions, action, primary) {
		return $(`<button class="btn btn-sm ${primary ? "btn-primary" : "btn-default"}">${label}</button>`)
			.appendTo($actions)
			.on("click", action);
	}

	note(text, indicator) {
		const colour = { blue: "var(--blue-50, #ebf5ff)", orange: "var(--orange-50, #fff5eb)", green: "var(--green-50, #eafaf0)", red: "var(--red-50, #fff0f0)" }[indicator || "blue"];
		return `<div style="background: ${colour}; border-radius: 8px; padding: 12px 14px; margin: 12px 0;">${text}</div>`;
	}

	// ------------------------------------------------------------ step 1
	step_company() {
		const { $form, $actions } = this.frame(
			1,
			__("Which company, and who sends its invoices?"),
			__("Run this again any time to change keys, switch Sandbox to Production, or add another company.")
		);
		const supported = this.companies.filter((c) => c.supported).map((c) => c.name);
		this.fg = new frappe.ui.FieldGroup({
			parent: $form,
			fields: [
				{
					fieldname: "company",
					label: __("Company"),
					fieldtype: "Select",
					options: [""].concat(supported),
					default: supported.includes(this.state.company) ? this.state.company : "",
					reqd: 1,
					description: this.companies.some((c) => !c.supported)
						? __("Only companies in a supported country are listed (United Arab Emirates, Oman, Belgium, Nigeria). Set the Country on the Company first.")
						: "",
					onchange: () => this.load_context(),
				},
				{ fieldname: "country_html", fieldtype: "HTML" },
				{ fieldname: "provider", label: __("Provider"), fieldtype: "Select", options: [""], onchange: () => this.load_context() },
				{
					fieldname: "environment",
					label: __("Environment"),
					fieldtype: "Select",
					options: ["Sandbox", "Pre-Production", "Production"],
					default: this.state.environment,
					description: __("Start with Sandbox: test invoices go to the provider's sandbox and are never reported for real. Run the setup again with Production when you go live."),
					onchange: () => this.load_context(),
				},
				{ fieldname: "row_html", fieldtype: "HTML" },
			],
		});
		this.fg.make();
		this.button(__("Next"), $actions, () => this.to_keys(), true);
		if (this.fg.get_value("company")) {
			this.load_context();
		}
	}

	load_context() {
		const company = this.fg.get_value("company");
		if (!company) {
			return;
		}
		const provider = company === this.state.company ? this.fg.get_value("provider") : null;
		const environment = this.fg.get_value("environment");
		frappe.xcall(API + "get_context", { company, provider, environment }).then((ctx) => {
			this.ctx = ctx;
			this.state.company = company;
			this.state.provider = ctx.provider;
			this.state.environment = environment || ctx.environment;
			const provider_field = this.fg.get_field("provider");
			provider_field.df.options = [""].concat(ctx.providers || []);
			provider_field.df.label = __((ctx.labels && ctx.labels.provider_label) || "Provider");
			provider_field.refresh();
			if (ctx.provider && this.fg.get_value("provider") !== ctx.provider) {
				this.fg.set_value("provider", ctx.provider);
			}
			this.fg.get_field("country_html").$wrapper.html(
				`<p class="text-muted">${__("Country")}: <b>${frappe.utils.escape_html(ctx.country)}</b></p>`
			);
			let row_text = "";
			if (ctx.row) {
				row_text = this.note(
					__("This updates the existing settings {0} (now on {1}). Keys you leave blank stay as they are.", [
						`<a href="/app/e-invoice-settings/${encodeURIComponent(ctx.row.name)}">${frappe.utils.escape_html(ctx.row.name)}</a>`,
						__(ctx.row.environment || "Sandbox"),
					])
				);
			}
			if (this.state.environment === "Production") {
				row_text += this.note(
					__("Production reports invoices to the tax authority for real. Use the keys from your live account."),
					"orange"
				);
			}
			this.fg.get_field("row_html").$wrapper.html(row_text);
		});
	}

	to_keys() {
		const v = this.fg.get_values();
		if (!v) {
			return;
		}
		if (!v.provider) {
			frappe.msgprint(__("Pick the provider that sends your invoices."));
			return;
		}
		this.state.environment = v.environment;
		frappe
			.xcall(API + "get_context", { company: v.company, provider: v.provider, environment: v.environment })
			.then((ctx) => {
				this.ctx = ctx;
				this.step_keys();
			});
	}

	// ------------------------------------------------------------ step 2
	step_keys() {
		const ctx = this.ctx;
		const env = this.state.environment;
		const test = env !== "Production";
		const { $form, $actions } = this.frame(
			2,
			test ? __("{0} sandbox keys", [ctx.provider]) : __("{0} production keys", [ctx.provider]),
			test
				? __("From your provider's sandbox / test account. They are stored separately from the production keys.")
				: __("From your provider's live account.")
		);
		const stored = (ctx.row && ctx.row.stored) || {};
		const as_field = (spec) => {
			const has = spec.fieldtype === "Password" || spec.secret ? stored[spec.fieldname] : !!stored[spec.fieldname];
			const df = {
				fieldname: spec.fieldname,
				label: __(spec.label),
				fieldtype: spec.fieldtype,
				description: spec.description ? __(spec.description) : "",
				reqd: spec.reqd && !has ? 1 : 0,
			};
			if (spec.fieldtype === "Password" || spec.secret) {
				if (has) {
					df.description = (df.description ? df.description + " " : "") + __("Already stored; leave blank to keep it.");
				}
			} else if (stored[spec.fieldname]) {
				df.default = stored[spec.fieldname];
			}
			return df;
		};

		const fields = [{ fieldtype: "Section Break", label: __("Connection") }];
		if (ctx.requires_ip_whitelist) {
			const ip = ctx.server_ip
				? `<b style="font-size: 1.1em; user-select: all;">${frappe.utils.escape_html(ctx.server_ip)}</b>`
				: `<b>${__("unknown")}</b> (${__("ask your hosting provider, or set einvoice_outbound_ip in site_config.json")})`;
			fields.push({
				fieldname: "ip_note",
				fieldtype: "HTML",
				options: this.note(`${frappe.utils.escape_html(__(ctx.setup_notes || ""))}<br><br>${__("This server's IP")}: ${ip}`, "orange"),
			});
		} else if (ctx.setup_notes) {
			fields.push({ fieldname: "setup_note", fieldtype: "HTML", options: this.note(frappe.utils.escape_html(__(ctx.setup_notes))) });
		}
		fields.push({
			fieldname: "base_url",
			label: test ? __("Sandbox Base URL") : __("Production Base URL"),
			fieldtype: "Data",
			default: ctx.base_url || "",
			reqd: ctx.base_url ? 0 : 1,
			description: ctx.base_url ? __("Filled in from the provider. Change it only if your provider told you to.") : __("Your provider's API address for this environment."),
		});
		(ctx.fields || []).forEach((spec) => fields.push(as_field(spec)));
		if (ctx.auth_type === "certificate") {
			fields.push({
				fieldname: "cert_note",
				fieldtype: "HTML",
				options: this.note(__("Attach the certificate file on the settings form after this setup.")),
			});
		}
		if ((ctx.provider_fields || []).length) {
			fields.push({ fieldtype: "Section Break", label: __("{0} details", [ctx.country]) });
			ctx.provider_fields.forEach((spec) => fields.push(as_field(spec)));
		}

		const labels = ctx.labels || {};
		fields.push({ fieldtype: "Section Break", label: __("Company identity") });
		fields.push({
			fieldname: "tax_id",
			label: __(labels.tax_id_label || "Tax ID"),
			fieldtype: "Data",
			default: ctx.tax_id || "",
			reqd: 1,
			description: __("Saved on the Company. It appears on every invoice."),
		});
		if (labels.uses_peppol !== false) {
			fields.push({
				fieldname: "participant_id",
				label: __("Peppol ID"),
				fieldtype: "Data",
				default: (ctx.row && ctx.row.participant_id) || "",
				description: __("As registered with your access point, e.g. 0208:0123456789."),
			});
		}

		this.fg = new frappe.ui.FieldGroup({ parent: $form, fields });
		this.fg.make();
		this.button(__("Back"), $actions, () => this.step_company());
		this.button(__("Save and continue"), $actions, () => this.save_keys(), true);
	}

	save_keys() {
		const v = this.fg.get_values();
		if (!v) {
			return;
		}
		const values = {};
		const names = ["base_url"]
			.concat((this.ctx.fields || []).map((f) => f.fieldname))
			.concat((this.ctx.provider_fields || []).map((f) => f.fieldname));
		names.forEach((name) => {
			if (v[name]) {
				values[name] = v[name];
			}
		});
		frappe
			.xcall(
				API + "save",
				{
					company: this.state.company,
					provider: this.state.provider,
					environment: this.state.environment,
					values,
					tax_id: v.tax_id,
					participant_id: v.participant_id === undefined ? null : v.participant_id,
				},
				"POST"
			)
			.then((name) => {
				this.state.settings = name;
				this.step_test();
			});
	}

	// ------------------------------------------------------------ step 3
	step_test() {
		const env = this.state.environment;
		const { $form, $actions } = this.frame(
			3,
			__("Test the connection"),
			__("Saved as {0}. Test the keys now; nothing is sent to the tax authority by this test.", [
				`<a href="/app/e-invoice-settings/${encodeURIComponent(this.state.settings)}">${frappe.utils.escape_html(this.state.settings)}</a>`,
			])
		);
		const $result = $(`<div></div>`).appendTo($form);
		const $live = $(`<div style="margin-top: 16px;"></div>`).appendTo($form);
		$live.html(`
			<label class="checkbox" style="display: flex; gap: 8px; align-items: center;">
				<input type="checkbox" class="use-for-submission" checked>
				<span>${__("Use for Submission: send this company's invoices through {0} ({1})", [
					frappe.utils.escape_html(this.state.provider),
					__(env),
				])}</span>
			</label>
			<p class="text-muted text-small">${
				env === "Production"
					? __("Submitted invoices will be reported for real.")
					: __("Submitted invoices go to the sandbox only. Run the setup again with Production to go live.")
			}</p>`);

		const run_test = () => {
			$result.html(this.note(__("Testing...")));
			frappe
				.xcall(API + "test_connection", { settings_name: this.state.settings }, "POST")
				.then((r) => {
					const ok = !!(r && r.passed);
					const detail = (r && r.message) || "";
					$result.html(
						ok
							? this.note(__("Connected. The provider accepted the keys.") + (detail ? `<br>${frappe.utils.escape_html(detail)}` : ""), "green")
							: this.note(
									__("The provider did not accept the keys.") +
										(detail ? `<br>${frappe.utils.escape_html(detail)}` : "") +
										(this.ctx.requires_ip_whitelist ? `<br>${__("Check that this server's IP is whitelisted.")}` : ""),
									"red"
							  )
					);
					this.state.tested = ok;
				})
				.catch(() => $result.html(this.note(__("The test failed; see the message above."), "red")));
		};

		this.button(__("Back"), $actions, () => this.step_keys());
		this.button(__("Test connection"), $actions, run_test);
		this.button(__("Finish"), $actions, () => this.finish($live.find(".use-for-submission").is(":checked")), true);
		run_test();
	}

	finish(use_for_submission) {
		const go = () =>
			frappe
				.xcall(API + "finish", { settings_name: this.state.settings, use_for_submission: use_for_submission ? 1 : 0 }, "POST")
				.then((r) => {
					frappe.boot.einvoice_setup_pending = 0;
					const { $form, $actions } = this.frame(4, __("E-invoicing is set up"), "");
					$form.html(
						this.note(
							r.use_for_submission
								? __("Invoices of {0} now go through {1} on {2} when you submit them.", [
										frappe.utils.escape_html(this.state.company),
										frappe.utils.escape_html(this.state.provider),
										__(r.environment),
								  ])
								: __("Saved. Tick Use for Submission on the settings when you are ready."),
							"green"
						)
					);
					this.button(__("Open the settings"), $actions, () => frappe.set_route("Form", "E-Invoice Settings", r.name));
					this.button(__("Create a test invoice"), $actions, () => frappe.new_doc("Sales Invoice", { company: this.state.company }), true);
					this.button(__("Set up another company"), $actions, () => this.start());
				});
		if (use_for_submission && !this.state.tested) {
			frappe.confirm(__("The connection test has not passed. Use these settings for submission anyway?"), go);
		} else {
			go();
		}
	}
}
