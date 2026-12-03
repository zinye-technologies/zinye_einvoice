"""Nigeria: which events and sweeps send an invoice's payment status to NRS."""

import frappe
import pytest

from tests.fake_frappe import Doc, _dict, store
from zinye_einvoice.countries.ng.nrs import payments

SI = "Sales Invoice"
SYNC = "zinye_einvoice.countries.ng.nrs.payments.sync_payment_status"


@pytest.fixture
def nrs_site(monkeypatch):
	class Meta:
		def has_field(self, fieldname):
			return fieldname == payments.FIELD

	monkeypatch.setattr(frappe, "get_meta", lambda doctype: Meta())
	for name, irn in (("SINV-1", "IRN-1"), ("SINV-2", "IRN-2"), ("SINV-NO-IRN", "")):
		store.docs[(SI, name)] = Doc(doctype=SI, name=name, custom_nrs_irn=irn)
	return frappe.calls.enqueued


def queued(enqueued):
	return [kw["invoice_name"] for method, kw in enqueued if method == SYNC]


def test_journal_entry_queues_the_invoices_it_settles(nrs_site):
	je = _dict(
		accounts=[
			_dict(reference_type="Sales Invoice", reference_name="SINV-2"),
			_dict(reference_type="Sales Invoice", reference_name="SINV-1"),
			_dict(reference_type="Sales Invoice", reference_name="SINV-1"),
			_dict(reference_type="Sales Invoice", reference_name="SINV-NO-IRN"),  # never cleared
			_dict(reference_type="Purchase Invoice", reference_name="PINV-1"),
			_dict(reference_type=None, reference_name=None),
		]
	)
	payments.journal_entry_changed(je)
	assert queued(nrs_site) == ["SINV-1", "SINV-2"]


def test_credit_note_queues_the_original(nrs_site):
	payments.credit_note_changed(_dict(is_return=1, return_against="SINV-1"))
	payments.credit_note_changed(_dict(is_return=0, return_against=None))
	assert queued(nrs_site) == ["SINV-1"]


def test_nothing_is_queued_without_the_nrs_fields(monkeypatch):
	payments.journal_entry_changed(
		_dict(accounts=[_dict(reference_type="Sales Invoice", reference_name="SINV-1")])
	)
	payments.credit_note_changed(_dict(is_return=1, return_against="SINV-1"))
	assert payments.sweep_payment_statuses() == []
	assert queued(frappe.calls.enqueued) == []


@pytest.mark.parametrize(
	"total, outstanding, stored, expected",
	[
		(10750, 10750, "", False),  # nothing paid: PENDING is never sent
		(10750, 0, "", True),
		(10750, 0, "PAID", False),
		(10750, 750, "", True),
		(10750, 750, "PARTIAL 10000.00", False),
		(10750, 750, "PARTIAL 5000.00", True),  # paid more since
	],
)
def test_needs_update(total, outstanding, stored, expected):
	assert payments.needs_update(total, outstanding, stored) is expected


def test_sweep_queues_invoices_whose_status_changed(nrs_site, monkeypatch):
	seen = {}

	def get_all(doctype, **kwargs):
		seen.update(kwargs)
		return [
			_dict(name="SINV-1", grand_total=10750, outstanding_amount=0, custom_nrs_payment_status=None),
			_dict(name="SINV-2", grand_total=10750, outstanding_amount=10750, custom_nrs_payment_status=None),
		]

	monkeypatch.setattr(frappe, "get_all", get_all, raising=False)
	assert payments.sweep_payment_statuses() == ["SINV-1"]
	assert queued(nrs_site) == ["SINV-1"]
	assert seen["filters"]["custom_reporting_status"] == "reported"
	assert seen["filters"]["is_return"] == 0
