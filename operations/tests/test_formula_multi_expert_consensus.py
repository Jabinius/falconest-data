from scripts.summarize_formula_multi_expert_consensus import (
    canonical_tokens,
    similarity,
)


def test_similarity_ignores_spacing_and_left_right_wrappers() -> None:
    left = r"\left( x + y \right)"
    right = r"(x+y)"

    assert canonical_tokens(left) == canonical_tokens(right)
    assert similarity(left, right) == 1.0


def test_similarity_keeps_material_symbol_difference() -> None:
    assert similarity(r"x+y", r"x-y") < 1.0
