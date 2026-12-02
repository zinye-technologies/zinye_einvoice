// Loaded on every desk page (hooks.app_include_js). After the first-run
// setup wizard, where "Set up e-invoicing" was ticked, offer the setup page
// once per session to System Managers (core/onboarding.boot_session).
$(document).on("app_ready", function () {
	if (!frappe.boot.einvoice_setup_pending) {
		return;
	}
	const route = frappe.get_route_str ? frappe.get_route_str() : "";
	if (route === "e-invoice-setup" || sessionStorage.getItem("einvoice_setup_offered")) {
		return;
	}
	try {
		sessionStorage.setItem("einvoice_setup_offered", "1");
	} catch (e) {
		// private mode: the offer just comes back next page load
	}
	frappe.confirm(
		__("Finish setting up e-invoicing now? It takes a few minutes: provider, keys and a connection test."),
		() => frappe.set_route("e-invoice-setup")
	);
});
