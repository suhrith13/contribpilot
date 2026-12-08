import pytest
from textkit.retry import call_with_retry


def test_reraise():
    def fail():
        raise ValueError("x")

    with pytest.raises(ValueError):
        call_with_retry(fail)
