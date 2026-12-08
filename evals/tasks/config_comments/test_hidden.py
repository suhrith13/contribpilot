from textkit.config import parse_config


def test_cfg():
    assert parse_config("# c\n\na = 1\n") == {"a": "1"}
