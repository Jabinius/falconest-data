from scripts.evaluate_xfund_multilingual_forms_matrix import (
    _longest_contiguous_ratio,
    normalize_text,
)


def test_normalize_text_is_nfkc_and_whitespace_insensitive() -> None:
    assert normalize_text("Ａ  B\nC") == "ABC"
    assert normalize_text("Straße", caseless=True) == "strasse"


def test_longest_contiguous_ratio_does_not_treat_reordered_text_as_exact() -> None:
    assert _longest_contiguous_ratio("abcdefghij", "xxabcdefghijyy") == 1.0
    assert _longest_contiguous_ratio("abcdefghij", "abcdeXXfghij") == 0.5
