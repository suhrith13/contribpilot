from textkit.dicts import merge


def test_merge():
    a = {"x": 1}
    result = merge(a, {"y": 2})
    assert result == {"x": 1, "y": 2} and a == {"x": 1}
