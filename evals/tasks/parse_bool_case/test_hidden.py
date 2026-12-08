from textkit.convert import parse_bool


def test_case():
    assert parse_bool("Yes") and parse_bool(" TRUE ")
    assert not parse_bool("no")
