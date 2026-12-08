from textkit.time import format_duration


def test_duration():
    assert format_duration(3661) == "1h 1m 1s"
