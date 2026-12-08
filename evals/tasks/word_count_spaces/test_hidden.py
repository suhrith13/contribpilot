from textkit.words import word_count


def test_counts():
    assert word_count("a  b") == 2
    assert word_count("") == 0
