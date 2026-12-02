# Tests

Bench-free unit tests for the pure parts of the app (numbers, codes, country
profiles, the UBL builder). They use a small fake `frappe`
(`tests/fake_frappe.py`), so no bench, database or Redis is needed.

```sh
pip install pytest lxml requests saxonche
python tests/peppol/fetch_rules.py   # once: official Peppol BIS 3.0 rules -> tests/peppol/.cache
python -m pytest
```

`tests/unit/test_peppol_rules.py` builds invoices for a set of scenarios and
runs them through the official CEN EN 16931 and Peppol BIS Billing 3.0
Schematron rules, the same checks a Peppol access point runs. Without the
compiled rules those tests are skipped locally; CI fetches the rules and sets
`EINVOICE_REQUIRE_PEPPOL_RULES=1`, so there they always run.

To add a case, add a `scenario_<name>()` function returning an invoice.
