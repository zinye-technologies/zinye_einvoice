"""The shared fixture used to carry UAE (Emirate, FZ beneficiary, RCM, Marmin)
and Oman (governorate, special zone, custom_om_*) fields, so every site got
every country's fields. They now come only from the country fixtures, for
countries with a Company. This removes the leftovers on existing sites."""

from zinye_einvoice.core.setup import remove_unused_country_fields


def execute():
	removed = remove_unused_country_fields()
	if removed:
		print(f"E-Invoice: removed fields of countries not used on this site: {', '.join(removed)}")
