from scripts.analyze_xfund_scan_text_errors import _features, _length_bin


def test_error_features_are_gold_free_categories_not_replacements() -> None:
    assert _length_bin(4) == "01-04"
    assert _length_bin(12) == "05-12"
    assert _length_bin(30) == "13-30"
    assert _length_bin(31) == "31+"
    assert set(_features("ÉTÉ 2024!")) == {
        "contains_digit",
        "contains_diacritic",
        "contains_punctuation",
        "all_caps",
    }
