"""French display of amounts and numbers in the templates."""

from app.services.formatting import decimal_fr, euros, number_fr


def test_numbers_are_shown_the_french_way():
    assert euros(123456789) == "1\u202f234\u202f567,89" and euros(-5) == "-0,05"
    assert decimal_fr(3.6) == "3,60"
    assert [number_fr(28.0), number_fr(96.5), number_fr(12), number_fr(None)] == ["28", "96,5", "12", "—"]
    assert number_fr(1234.25) == "1 234,25"
