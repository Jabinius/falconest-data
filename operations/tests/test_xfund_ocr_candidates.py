from scripts.evaluate_xfund_ocr_candidates import _matches


def test_candidate_matching_keeps_strict_and_fuzzy_separate() -> None:
    assert _matches("abcdef", "xxabcdefyy") == (True, True)
    assert _matches("abcdefghij", "xxabcdefghiXyy") == (False, True)
    assert _matches("abcdefghij", "abcXYZ") == (False, False)
