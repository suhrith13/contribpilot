from textkit.files import extension


def test_ext():
    assert extension("archive.tar.gz") == "gz"
    assert extension("README") == ""
