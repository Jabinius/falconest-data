from __future__ import annotations

import re
from collections import Counter

from scripts.run_formula_arbitration import _locate_primary_formula
from scripts.run_formula_syntax_repair import (
    _mixed_inline_delimiter_candidates,
    _paired_inline_parenthesis_candidates,
    _repair_candidate,
)


TOKEN = re.compile(r"\\[A-Za-z]+|[A-Za-z0-9]+")


def test_repair_candidate_removes_only_leading_outer_alignment_marker() -> None:
    original = r" & \left(C_1 + x_2\right)"

    repaired, transforms = _repair_candidate(original)

    assert repaired == r"  \left(C_1 + x_2\right)"
    assert transforms == [
        "remove-leading-alignment-marker-outside-environment"
    ]
    assert Counter(TOKEN.findall(original)) == Counter(TOKEN.findall(repaired))


def test_repair_candidate_keeps_recognized_tokens_when_replacing_separator() -> None:
    original = (
        r"\begin{aligned} C_1 &= 2 \\ x_2 &= 3 \end{aligned}"
        r" & \left(y_4 + 5\right)"
    )

    repaired, transforms = _repair_candidate(original)

    assert r"\end{aligned} \qquad \left" in repaired
    assert transforms == ["replace-outer-alignment-marker-with-spacing"]
    original_tokens = Counter(TOKEN.findall(original))
    repaired_tokens = Counter(TOKEN.findall(repaired))
    for token, count in original_tokens.items():
        assert repaired_tokens[token] >= count


def test_repair_candidate_does_not_change_valid_alignment_content() -> None:
    original = r"\begin{aligned}a &= b \\ c &= d\end{aligned}"

    repaired, transforms = _repair_candidate(original)

    assert repaired == original
    assert transforms == []


def test_repair_candidate_removes_orphan_trailing_environment_close() -> None:
    original = (
        r"\left|\begin{matrix}1&0\\0&1\end{matrix}\right|"
        r"=1.\\ \end{matrix}"
    )

    repaired, transforms = _repair_candidate(original)

    assert repaired == r"\left|\begin{matrix}1&0\\0&1\end{matrix}\right|=1."
    assert transforms == ["remove-orphan-trailing-environment-close"]


def test_repair_candidate_closes_one_trailing_environment() -> None:
    original = (
        r"\begin{array}{l}a=b\\c=d\end{array}"
        r"\text{ gives }\begin{array}{l}x=y"
    )

    repaired, transforms = _repair_candidate(original)

    assert repaired == original + r"\end{array}"
    assert transforms == ["close-single-trailing-environment"]


def test_repair_candidate_does_not_guess_through_mismatched_environments() -> None:
    original = r"\begin{array}{l}a\\b\end{matrix}"

    repaired, transforms = _repair_candidate(original)

    assert repaired == original
    assert transforms == []


def test_mixed_inline_delimiter_candidate_preserves_formula_payload() -> None:
    markdown = r"The sum of $n!\) terms equals $\det I = 1$."

    candidates = _mixed_inline_delimiter_candidates(markdown)

    assert candidates == [
        {
            "start": 11,
            "end": 16,
            "original": r"$n!\)",
            "replacement": r"\(n!\)",
            "latex": "n!",
            "transform": "normalize-dollar-open-backslash-paren-close",
        }
    ]


def test_mixed_inline_delimiter_candidate_ignores_balanced_math() -> None:
    assert _mixed_inline_delimiter_candidates(r"$n!$ and \(m!\)") == []


def test_mixed_inline_delimiter_candidate_repairs_orphan_parenthesis() -> None:
    markdown = "What is the eigenvalue matrix for $A + 2I)?$ What next?"

    candidates = _mixed_inline_delimiter_candidates(markdown)

    assert candidates == [
        {
            "start": 34,
            "end": 44,
            "original": "$A + 2I)?$",
            "replacement": "$A + 2I$?",
            "latex": "A + 2I",
            "transform": "remove-orphan-trailing-parenthesis",
        }
    ]


def test_paired_inline_parenthesis_candidate_moves_only_delimiters() -> None:
    markdown = r"The model  $ (-w^{2} $ would control wolves):"

    candidates = _paired_inline_parenthesis_candidates(markdown)

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["original"] == r"$ (-w^{2} $ would control wolves)"
    assert candidate["replacement"] == r" ($-w^{2} $ would control wolves)"
    assert candidate["latex"] == r"-w^{2}"
    assert candidate["transform"] == (
        "move-matched-parenthesis-outside-inline-math"
    )
    assert candidate["original"].replace("$", "") == candidate[
        "replacement"
    ].replace("$", "")


def test_paired_inline_parenthesis_candidate_rejects_unpaired_or_cross_sentence() -> None:
    assert _paired_inline_parenthesis_candidates(r"Keep $(-w^2$ unclosed.") == []
    assert _paired_inline_parenthesis_candidates(r"Keep $(-w^2$ here. Later)") == []
    assert _paired_inline_parenthesis_candidates(r"Keep $(x)$ balanced.") == []


def test_locate_primary_formula_aligns_contiguous_display_fragments() -> None:
    markdown = "\n".join(
        [
            "before",
            "$$a=b$$",
            "$$c=d$$",
            "$$e=f$$",
            "$$g=h$$",
            "after",
        ]
    )
    structured_latex = (
        r"\begin{aligned}"
        r"a&=b\\c&=d\\e&=f\\g&=h"
        r"\end{aligned}"
    )

    alignment = _locate_primary_formula(
        markdown,
        latex_source="not-present",
        latex=structured_latex,
    )

    assert alignment["method"] == "contiguous-display-formula-signature"
    assert alignment["fragment_count"] == 4
    assert alignment["source"] == "$$a=b$$\n$$c=d$$\n$$e=f$$\n$$g=h$$"
    assert alignment["similarity"] == 1.0
