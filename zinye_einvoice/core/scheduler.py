"""Provider-specific scheduled jobs, run only on sites that use the provider.

hooks.py's scheduler_events are the same for every site, so a provider job
listed there (e.g. KGRN's hourly pull of received invoices) used to run on
every tenant. Providers now declare their jobs under the
``einvoice_scheduled_jobs`` hook instead:

    einvoice_scheduled_jobs = {
        "hourly": {"<Provider name>": "dotted.path.to.job"},
    }

and a single shared entry in scheduler_events calls ``run_hourly``, which
runs a job only when the site has an enabled E-Invoice Settings row for that
provider.
"""

import frappe

HOOK = "einvoice_scheduled_jobs"


def providers_in_use():
	return set(
		frappe.get_all("E-Invoice Settings", filters={"enabled": 1}, pluck="provider", distinct=True)
	)


def jobs_for(frequency):
	"""{provider: [dotted paths]} declared for ``frequency`` by every installed app."""
	declared = (frappe.get_hooks(HOOK) or {}).get(frequency) or {}
	return {
		provider: paths if isinstance(paths, (list, tuple)) else [paths]
		for provider, paths in declared.items()
	}


def run(frequency):
	jobs = jobs_for(frequency)
	if not jobs:
		return []
	in_use = providers_in_use()
	ran = []
	for provider, paths in jobs.items():
		if provider not in in_use:
			continue
		for path in paths:
			try:
				frappe.get_attr(path)()
				ran.append(path)
			except Exception:
				frappe.log_error(frappe.get_traceback(), f"E-Invoice scheduled job failed - {provider}")
	return ran


def run_hourly():
	return run("hourly")
