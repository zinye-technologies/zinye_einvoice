frappe.pages['e-invoice-dashboard'].on_page_load = function (wrapper) {

	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: 'E-Invoice Dashboard',
		single_column: true
	});

	const body = $(page.body);

	// ✅ SECTIONS
	body.append(`<div id="needs-attention"></div>`);
	body.append(`<div id="dashboard-cards" style="margin-top:30px;"></div>`);
	body.append(`<div id="reporting-chart" style="margin-top:40px;"></div>`);
	body.append(`<div id="sales-invoice-list" style="margin-top:40px;"></div>`);
	body.append(`<div id="purchase-invoice-list" style="margin-top:40px;"></div>`);

	page.set_secondary_action(__("Refresh"), () => render_needs_attention());

	// ✅ CALL FUNCTIONS
	render_needs_attention();
	render_cards();
	render_reporting_chart();
	render_sales_invoice_list();
	render_purchase_invoice_list();
};



// ======================
// NEEDS ATTENTION: failed, rejected, stuck and retrying invoices, worst first
// ======================
const ATTENTION_COLORS = { Failed: "red", Rejected: "red", Stuck: "orange", Retrying: "yellow" };
const SEND_METHODS = {
	"Sales Invoice": "zinye_einvoice.core.submit_sales.send_einvoice",
	"Purchase Invoice": "zinye_einvoice.core.send_purchase.send_einvoice",
};

function render_needs_attention() {
	const container = $("#needs-attention");
	frappe.call({
		method: "zinye_einvoice.core.dashboard.needs_attention",
		args: { limit: 50 },
	}).then((r) => {
		const items = r.message || [];
		const esc = frappe.utils.escape_html;
		if (!items.length) {
			container.html(`
				<h4>${__("Needs attention")}</h4>
				<p class="text-muted">${__("Nothing needs attention: no failed, rejected or stuck invoices.")}</p>
			`);
			return;
		}
		const rows = items.map((item, i) => {
			const url = `/app/${frappe.router.slug(item.doctype)}/${encodeURIComponent(item.name)}`;
			const detail = item.reason === "Retrying" && item.next_retry
				? __("Next try {0}", [esc(item.next_retry)])
				: esc(item.error || item.reporting_status || item.status || "");
			// Rejected by the tax authority, Failed and Stuck can be sent again; Retrying is already on its way.
			const button = item.reason === "Retrying"
				? ""
				: `<button class="btn btn-xs btn-default ea-retry" data-i="${i}">${__("Retry")}</button>`;
			return `
				<tr>
					<td><span class="indicator-pill ${ATTENTION_COLORS[item.reason] || "gray"}">${__(item.reason)}</span></td>
					<td><a href="${url}">${esc(item.name)}</a><div class="text-muted small">${__(item.doctype)}</div></td>
					<td>${esc(item.party || "")}</td>
					<td>${esc(item.posting_date || "")}</td>
					<td class="text-right">${format_currency(item.grand_total, item.currency)}</td>
					<td class="small" style="max-width:420px; white-space:normal;">${detail}</td>
					<td>${button}</td>
				</tr>`;
		}).join("");
		container.html(`
			<h4>${__("Needs attention")} <span class="text-muted">(${items.length})</span></h4>
			<table class="table table-bordered">
				<thead><tr>
					<th>${__("Reason")}</th><th>${__("Invoice")}</th><th>${__("Party")}</th>
					<th>${__("Date")}</th><th class="text-right">${__("Total")}</th>
					<th>${__("Last error")}</th><th></th>
				</tr></thead>
				<tbody>${rows}</tbody>
			</table>
		`);
		container.find(".ea-retry").on("click", function () {
			const item = items[$(this).data("i")];
			const btn = $(this).prop("disabled", true);
			frappe.call({
				method: SEND_METHODS[item.doctype],
				args: { invoice_name: item.name },
				freeze: true,
			}).then(() => {
				frappe.show_alert({ message: __("{0} queued to send again", [item.name]), indicator: "green" });
				render_needs_attention();
			}).catch(() => btn.prop("disabled", false));
		});
	});
}



// ======================
// ✅ COMMON COUNT
// ======================
function get_count(doctype, filters) {
	return frappe.call({
		method: "frappe.client.get_count",
		args: { doctype, filters }
	}).then(r => r.message || 0);
}



// ======================
// ✅ CARDS
// ======================
function render_cards() {

	const container = $('#dashboard-cards');
	container.empty();

	const doctypes = ["Sales Invoice", "Purchase Invoice"];

	const sections = [
		{ title: "Reported", field: "custom_reporting_status", value: "reported", color: "#28a745" },
		{ title: "Success From ASP", field: "custom_einvoice_status", value: "Success", color: "#17a2b8" },
		{ title: "Failed", field: "custom_reporting_status", value: "failed", color: "#dc3545" },
		{ title: "Not Submitted", field: "custom_einvoice_status", value: "Not Submitted", color: "#ffc107" },
		{ title: "Cancelled", field: "docstatus", value: 2, color: "#6c757d" }
	];

	for (let i = 0; i < sections.length; i += 3) {

		let row_div = $(`<div class="row" style="margin-bottom:30px;"></div>`);

		sections.slice(i, i + 3).forEach(section => {

			// let section_div = $(`
			// 	<div class="col-lg-4">
			// 		<h4 style="margin-bottom:20px; margin-left:60px;">${section.title}</h4>
			// 		<div class="row inner-row"></div>
			// 	</div>
			// `);
			let section_div = $(`
				<div class="col-lg-4">
					<h4 style="
						text-align: center;
						margin-top:25px;
						margin-bottom: 20px;
						font-weight: 600;
					">
						${section.title}
					</h4>

					<div class="row inner-row justify-content-center"></div>
				</div>
			`);

			const inner_row = section_div.find('.inner-row');

			Promise.all(doctypes.map(dt => {

				let filters = {};

				if (section.field === "docstatus") {
					filters.docstatus = 2;
				} else {
					filters[section.field] = section.value;
				}

				return get_count(dt, filters);

			})).then(([sales_count, purchase_count]) => {

				const cards = [
					{ label: "Sales Invoice", value: sales_count },
					{ label: "Purchase Invoice", value: purchase_count }
				];

				cards.forEach(card => {

					const reportName = card.label === "Sales Invoice"
						? "E-Invoice Sales Status Report"
						: "E-Invoice Purchase Status Report";

					const url = `/app/query-report/${encodeURIComponent(reportName)}?status=${encodeURIComponent(section.title)}`;

					inner_row.append(`
						<div class="col-md-6">
							<a href="${url}" style="text-decoration:none; color:inherit;">
								<div style="
									background:#fff;
									padding:19px;
									border-radius:12px;
									box-shadow:0 2px 6px rgba(0,0,0,0.1);
									text-align:center;
									margin-bottom:15px;
								">
									<h5>${card.label}</h5>
									<p>${section.title}</p>
									<h2 style="color:${section.color};">${card.value}</h2>
								</div>
							</a>
						</div>
					`);
				});

			});

			row_div.append(section_div);
		});

		container.append(row_div);
	}
}



// ======================
// ✅ CHART
// ======================
function render_reporting_chart() {

	Promise.all([
		get_count("Sales Invoice", { custom_reporting_status: "reported" }),
		get_count("Sales Invoice", { custom_reporting_status: "failed" }),
		get_count("Purchase Invoice", { custom_reporting_status: "reported" }),
		get_count("Purchase Invoice", { custom_reporting_status: "failed" })
	]).then(([s_reported, s_failed, p_reported, p_failed]) => {

		new frappe.Chart("#reporting-chart", {
			title: "Reporting Status",
			data: {
				labels: ["Reported", "Failed"],
				datasets: [
					{ name: "Sales", values: [s_reported, s_failed] },
					{ name: "Purchase", values: [p_reported, p_failed] }
				]
			},
			type: 'bar',
			height: 300
		});

	});
}



// ======================
// ✅ SALES LIST
// ======================
function render_sales_invoice_list() {

	frappe.call({
		method: "frappe.client.get_list",
		args: {
			doctype: "Sales Invoice",
			fields: [
				"name",
				"customer",
				"posting_date",
				"custom_reporting_status",
				"custom_einvoice_status",
				"grand_total"
			],
			limit_page_length: 20,
			order_by: "posting_date desc"
		},
		callback: function (r) {

			if (r.message) {

				let rows = r.message.map(row => `
					<tr>
						<td>${frappe.utils.escape_html(row.name)}</td>
						<td>${frappe.utils.escape_html(row.customer || "")}</td>
						<td>${row.posting_date}</td>
						<td>${row.custom_reporting_status || '-'}</td>
						<td>${row.custom_einvoice_status || 'Not Submitted'}</td>
						<td>${row.grand_total}</td>
					</tr>
				`).join("");

				let html = `
					<h4>Sales Invoice List</h4>
					<table class="table table-bordered">
						<thead>
							<tr>
								<th>Invoice</th>
								<th>Customer</th>
								<th>Date</th>
								<th>Reporting</th>
								<th>E-Invoice Status</th>
								<th>Total</th>
							</tr>
						</thead>
						<tbody>${rows}</tbody>
					</table>
				`;

				$("#sales-invoice-list").html(html);
			}
		}
	});
}



// ======================
// ✅ PURCHASE LIST
// ======================
function render_purchase_invoice_list() {

	frappe.call({
		method: "frappe.client.get_list",
		args: {
			doctype: "Purchase Invoice",
			fields: [
				"name",
				"supplier",
				"posting_date",
				"custom_reporting_status",
				"custom_einvoice_status",
				"grand_total"
			],
			limit_page_length: 20,
			order_by: "posting_date desc"
		},
		callback: function (r) {

			if (r.message) {

				let rows = r.message.map(row => `
					<tr>
						<td>${frappe.utils.escape_html(row.name)}</td>
						<td>${frappe.utils.escape_html(row.supplier || "")}</td>
						<td>${row.posting_date}</td>
						<td>${row.custom_reporting_status || '-'}</td>
						<td>${row.custom_einvoice_status || 'Not Submitted'}</td>
						<td>${row.grand_total}</td>
					</tr>
				`).join("");

				let html = `
					<h4>Purchase Invoice List</h4>
					<table class="table table-bordered">
						<thead>
							<tr>
								<th>Invoice</th>
								<th>Supplier</th>
								<th>Date</th>
								<th>Reporting</th>
								<th>E-Invoice Status</th>
								<th>Total</th>
							</tr>
						</thead>
						<tbody>${rows}</tbody>
					</table>
				`;

				$("#purchase-invoice-list").html(html);
			}
		}
	});
}