from pipeline.normalize.formula_syntax import (
    formula_renderability_risks,
    formula_structure_errors,
    repair_formula_syntax,
)


def test_repairs_single_unclosed_trailing_environment() -> None:
    source = r"\begin{array}{l}x\\y"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == source + r"\end{array}"
    assert transforms == ["close-single-trailing-environment"]
    assert formula_structure_errors(repaired) == []


def test_removes_only_orphan_trailing_environment_close() -> None:
    source = r"x+y\\ \end{matrix}"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == "x+y"
    assert transforms == ["remove-orphan-trailing-environment-close"]
    assert formula_structure_errors(repaired) == []


def test_does_not_guess_unbalanced_recognized_content() -> None:
    source = r"(ad-bc)(ps-qr)=x)"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == source
    assert transforms == []
    assert formula_structure_errors(repaired) == ["unbalanced_parentheses"]


def test_removes_only_punctuation_adjacent_orphan_parenthesis() -> None:
    source = "A + 2I)?"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == "A + 2I?"
    assert transforms == ["remove-orphan-trailing-parenthesis"]
    assert formula_structure_errors(repaired) == []


def test_does_not_remove_parenthesis_when_prefix_is_unbalanced() -> None:
    source = "(A + 2I)?"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == source
    assert transforms == []


def test_escapes_literal_blank_underscores_inside_text_without_filling_answer() -> None:
    source = r"\underline{\text{_____}}"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == r"\underline{\text{\_\_\_\_\_}}"
    assert transforms == ["escape-literal-underscores-inside-text"]
    assert formula_structure_errors(repaired) == []


def test_unwraps_nested_display_delimiters_without_content_change() -> None:
    source = r"\[\begin{array}{c}x\end{array}\]"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == r"\begin{array}{c}x\end{array}"
    assert transforms == ["unwrap-nested-display-delimiters"]


def test_removes_unpaired_leading_display_delimiter() -> None:
    source = r"\[\begin{array}{c}x\end{array}"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == r"\begin{array}{c}x\end{array}"
    assert transforms == ["unwrap-nested-display-delimiters"]


def test_flags_invalid_array_alignment_for_visual_fallback() -> None:
    source = r"\begin{array}{r=r}x&y\end{array}"

    assert formula_structure_errors(source) == []
    assert formula_renderability_risks(source) == [
        "unsupported_array_alignment"
    ]


def test_half_open_intervals_are_not_delimiter_structure_errors() -> None:
    assert formula_structure_errors(r"x\in(-1,1]") == []
    assert formula_structure_errors(r"x\in[0,\infty)") == []


def test_non_interval_mixed_delimiters_remain_errors() -> None:
    assert formula_structure_errors(r"(x+y]") == [
        "unbalanced_brackets",
        "unbalanced_parentheses",
    ]


def test_repairs_ocr_n_to_arrow_without_touching_other_content() -> None:
    source = r"2\nto 3"

    repaired, transforms = repair_formula_syntax(source)

    assert repaired == r"2\to 3"
    assert transforms == ["repair-ocr-n-to-arrow"]


def test_closes_only_unambiguous_underline_text_wrapper() -> None:
    repaired, transforms = repair_formula_syntax(r"\underline{\text{Fe_{3}O_{4}}")

    assert repaired == r"\underline{\text{Fe_{3}O_{4}}}"
    assert transforms == ["close-unambiguous-underline-text-wrapper"]
    assert formula_structure_errors(repaired) == []

    unchanged, unchanged_transforms = repair_formula_syntax(
        r"\underline{\text{Fe_{3}O_{4}}} + x"
    )
    assert unchanged == r"\underline{\text{Fe_{3}O_{4}}} + x"
    assert "close-unambiguous-underline-text-wrapper" not in unchanged_transforms


def test_flags_known_katex_commands_for_source_visual_fallback() -> None:
    source = r"\boldmath x + \mathrel{=} y"

    risks = formula_renderability_risks(source)

    assert "unsupported_katex_command:boldmath" in risks
    assert "unsupported_katex_command:mathrel" in risks


def test_flags_double_subscript_for_source_visual_fallback_without_repairing() -> None:
    source = r"x_{i}_{\lambda_i}"

    assert "double_script" in formula_renderability_risks(source)
    repaired, transforms = repair_formula_syntax(source)
    assert repaired == source
    assert transforms == []


def test_flags_unmatched_left_right_commands_for_source_visual_fallback() -> None:
    source = r"\left\{x"

    assert "delimiter_command_mismatch" in formula_renderability_risks(source)
