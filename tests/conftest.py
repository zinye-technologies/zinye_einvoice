"""pytest setup for the bench-free unit tests in tests/unit.

Run from the repository root:

    pip install pytest
    python -m pytest tests/unit
"""

import pytest

from tests import fake_frappe

fake_frappe.install()


@pytest.fixture(autouse=True)
def clean_store():
	fake_frappe.store.reset()
	yield
	fake_frappe.store.reset()
