from scripts.summarize_residual_decontamination import is_text_leak


def test_text_leak_detects_contained_paragraph_but_not_diagram_labels() -> None:
    leaked, _, _, containment = is_text_leak(
        "x2 Reflection across line Rx2=-x2",
        "Reflection across line",
    )
    assert leaked is True
    assert containment is True
    clean, _, _, _ = is_text_leak(
        "x2 Rx1=x1 Rx2=-x2",
        "Reflection across line",
    )
    assert clean is False
