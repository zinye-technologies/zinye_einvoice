"""Keeping e-invoice records for the country's retention period."""

import datetime

import frappe
import pytest

from tests.fake_frappe import Doc, _dict, store
from zinye_einvoice.core import registry, retention
from zinye_einvoice.core.standards import BaseProfile

SI = "Sales Invoice"


class SixYears(BaseProfile):
	record_retention_years = 6


@pytest.fixture
def kept(monkeypatch):
	"""Company 'NG Co' keeps records 6 years; 'Free Co' has no period."""
	profiles = {"NG Co": SixYears(), "Free Co": BaseProfile()}
	monkeypatch.setattr(registry, "get_profile", lambda company: profiles[company])
	monkeypatch.setattr(frappe, "clear_last_message", lambda: None, raising=False)
	monkeypatch.setattr(frappe.utils, "formatdate", lambda d: str(d), raising=False)


def signed(name="SINV-1", company="NG Co", posting_date="2026-12-02", **fields):
	values = dict(
		doctype=SI,
		name=name,
		company=company,
		posting_date=posting_date,
		custom_reporting_status="reported",
		custom_nrs_irn="IRN-1",
	)
	values.update(fields)
	store.docs[(SI, name)] = Doc(**values)
	return store.docs[(SI, name)]


def payload_file(invoice="SINV-1", file_name="SINV-1_nrsmbs_payload.json"):
	return _dict(attached_to_doctype=SI, attached_to_name=invoice, file_name=file_name)


def test_retained_until_counts_whole_years():
	assert retention.retained_until("2026-12-02", 6) == datetime.date(2033, 1, 1)
	assert retention.retained_until("2026-01-01", 6) == datetime.date(2033, 1, 1)


def test_the_signed_payload_of_a_recent_invoice_is_kept(kept):
	signed()
	with pytest.raises(frappe.ValidationError, match="2033-01-01"):
		retention.file_on_trash(payload_file())


@pytest.mark.parametrize(
	"invoice_fields, file_name",
	[
		({}, "photo-of-receipt.jpg"),  # not one of the app's files
		({"posting_date": "2019-06-30"}, None),  # period over (kept until 2026-01-01)
		({"company": "Free Co"}, None),  # country without a period
		({"custom_reporting_status": "failed", "custom_nrs_irn": None}, None),  # never signed
	],
)
def test_other_files_may_be_deleted(kept, invoice_fields, file_name):
	signed(**invoice_fields)
	retention.file_on_trash(payload_file(file_name=file_name or "SINV-1_nrsmbs_payload.json"))


def test_the_app_may_replace_its_own_files(kept):
	signed()
	with retention.replacing_files():
		retention.file_on_trash(payload_file(file_name="Submitted-XML-file SINV-1.xml"))
	with pytest.raises(frappe.ValidationError):
		retention.file_on_trash(payload_file(file_name="Submitted-XML-file SINV-1.xml"))


def test_success_log_is_kept_with_its_invoice(kept, monkeypatch):
	signed()
	monkeypatch.setattr(
		frappe.db, "exists", lambda doctype, name=None: (doctype, name) in store.docs, raising=False
	)
	with pytest.raises(frappe.ValidationError):
		retention.success_log_on_trash(_dict(name="LOG-1", invoice_number="SINV-1"))
	retention.success_log_on_trash(_dict(name="LOG-2", invoice_number="GONE-1"))
	retention.success_log_on_trash(_dict(name="LOG-3", invoice_number=None))


def test_nigeria_keeps_six_years():
	from zinye_einvoice.countries.ng.profile import NgProfile

	assert NgProfile.record_retention_years == 6
	assert BaseProfile.record_retention_years is None
