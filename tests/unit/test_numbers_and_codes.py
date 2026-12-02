from einvoice_erpgulf.core import codes, numbers


def test_money_rounds_half_up_to_currency_decimals():
	assert numbers.money(12.345) == "12.35"
	assert numbers.money(2.675) == "2.68"  # float 2.675 is 2.67499..., str() keeps it exact
	assert numbers.money(1.0005, 3) == "1.001"  # OMR has 3 decimals
	assert numbers.money(None) == "0.00"


def test_qty_and_num():
	assert numbers.qty(2) == "2.000000"
	assert numbers.num(21.0) == "21"
	assert numbers.num("5.50") == "5.5"


def test_split_code():
	assert codes.split_code("30 - Credit transfer") == ("30", "Credit transfer")
	assert codes.split_code("DL8.61.1.A-Cancellation") == ("DL8.61.1.A", "Cancellation")
	assert codes.split_code("S") == ("S", "S")


def test_country_code():
	assert codes.country_code("United Arab Emirates") == "AE"
	assert codes.country_code(" belgium ") == "BE"
	assert codes.country_code("Nigeria") == "NG"
	assert codes.country_code("Atlantis") is None
	assert codes.country_code(None) is None


def test_uom_to_unece():
	table = codes.uom_to_unece_table("C62")
	assert codes.uom_to_unece("Nos", table, "C62") == "C62"
	assert codes.uom_to_unece(None, table, "C62") == "C62"
