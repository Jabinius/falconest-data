from scripts.summarize_composite_formula_candidates import unwrap_formula


def test_unwrap_formula_removes_display_delimiters() -> None:
    assert unwrap_formula(r"\[x^2 + y^2\]") == "x^2 + y^2"


def test_unwrap_formula_preserves_unwrapped_content() -> None:
    assert unwrap_formula("x+y") == "x+y"
