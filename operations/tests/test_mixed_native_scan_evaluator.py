from scripts.evaluate_mixed_native_scan_matrix import native_anchors


def test_native_anchors_are_normalized_unique_and_nontrivial() -> None:
    anchors = native_anchors(
        "Short\nA sufficiently long native text line\n"
        "A sufficiently long native text line\nAnother useful source anchor"
    )
    assert anchors == [
        "Asufficientlylongnativetextline",
        "Anotherusefulsourceanchor",
    ]
