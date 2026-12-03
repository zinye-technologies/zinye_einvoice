"""E-Invoice Dashboard: which invoices need someone, worst first."""

import datetime

import frappe
import pytest

from tests.fake_frappe import NOW, _dict
from zinye_einvoice.core import dashboard

MIN = datetime.timedelta(minutes=1)


def row(status="", reporting="", next_retry=None, name="SINV-1", modified="2026-12-02 11:00:00", **extra):
	return _dict(
		name=name,
		company="Zinye NG",
		posting_date="2026-12-02",
		grand_total=100.0,
		currency="NGN",
		modified=modified,
		party="Buyer Ltd",
		custom_einvoice_status=status,
		custom_reporting_status=reporting,
		custom_einvoice_next_retry=next_retry,
		custom_einvoice_last_error=extra.get("error", ""),
	)


@pytest.mark.parametrize(
	"fields, expected",
	[
		(dict(status="Failed"), "Failed"),
		(dict(status="Success", reporting="Rejected"), "Rejected"),
		(dict(status="Success", reporting="failed"), "Rejected"),
		(dict(status="Queued", next_retry=NOW - MIN), "Stuck"),
		(dict(status="Sending", next_retry=NOW - MIN), "Stuck"),
		(dict(status="Queued", next_retry=NOW + MIN), None),  # a worker has it
		(dict(status="Retrying", next_retry=NOW + 5 * MIN), "Retrying"),
		(dict(status="Retrying", next_retry=NOW - 60 * MIN), "Stuck"),  # the sweep stopped
		(dict(status="Success", reporting="reported"), None),
		(dict(status="Success", reporting="pending"), None),
		(dict(status="Not Submitted"), None),
	],
)
def test_attention_reason(fields, expected):
	assert dashboard.attention_reason(row(**fields), NOW) == expected


def test_worst_first_then_newest():
	items = [
		{"name": "R-old", "reason": "Retrying", "modified": "2026-12-01"},
		{"name": "F-old", "reason": "Failed", "modified": "2026-12-01"},
		{"name": "S", "reason": "Stuck", "modified": "2026-12-02"},
		{"name": "F-new", "reason": "Failed", "modified": "2026-12-02"},
		{"name": "X", "reason": "Rejected", "modified": "2026-11-30"},
	]
	assert [i["name"] for i in dashboard.worst_first(items)] == ["F-new", "F-old", "X", "S", "R-old"]


def test_needs_attention_reads_through_get_list(monkeypatch):
	class Meta:
		def has_field(self, fieldname):
			return True

	calls = []

	def get_list(doctype, **kwargs):
		calls.append((doctype, kwargs))
		if doctype == "Sales Invoice":
			return [
				row("Queued", next_retry=NOW + MIN, name="SINV-OK"),
				row("Retrying", next_retry=NOW + MIN, name="SINV-R"),
				row("Failed", name="SINV-F", error="x" * 500),
			]
		return [row("Success", reporting="rejected", name="PINV-X")]

	monkeypatch.setattr(frappe, "get_meta", lambda doctype: Meta())
	monkeypatch.setattr(frappe, "get_list", get_list, raising=False)

	out = dashboard.needs_attention()
	assert [(i["doctype"], i["name"], i["reason"]) for i in out] == [
		("Sales Invoice", "SINV-F", "Failed"),
		("Purchase Invoice", "PINV-X", "Rejected"),
		("Sales Invoice", "SINV-R", "Retrying"),
	]
	assert len(out[0]["error"]) == dashboard.ERROR_PREVIEW
	# permission-aware list, submitted invoices only, party name per doctype
	assert all(kw["filters"] == {"docstatus": 1} for _dt, kw in calls)
	assert "customer_name as party" in calls[0][1]["fields"]
	assert "supplier_name as party" in calls[1][1]["fields"]


def test_needs_attention_limit_is_capped(monkeypatch):
	class Meta:
		def has_field(self, fieldname):
			return False

	monkeypatch.setattr(frappe, "get_meta", lambda doctype: Meta())
	assert dashboard.needs_attention(limit=10_000) == []
