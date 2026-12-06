from scripts.run_formula_continuation_repair import accepted_candidate_signatures
from scripts.run_formula_continuation_repair import alphanumeric_signature
from scripts.run_formula_continuation_repair import repair_markdown


def test_signature_ignores_spacing_structure_and_continuation_style() -> None:
    primary = r"\[(1+x)(1-3x+6x^2-21x^5+\dots)\]"
    auxiliary = (
        r"$$1 + x) \begin{array}{l}(1 - 3 x + 6 x ^ {2} "
        r"- 2 1 x ^ {5} + \& c.\end{array}$$"
    )

    assert alphanumeric_signature(primary) == alphanumeric_signature(auxiliary)


def test_candidate_gate_rejects_alphanumeric_disagreement() -> None:
    experiments = [
        {
            "records": [
                {
                    "block_id": "good",
                    "status": "COMPLETED",
                    "primary_candidate": r"\[-78x^{11}+\dots\]",
                    "glm_ocr_candidate": r"$$-7 8 x^{11}+\& c.$$",
                },
                {
                    "block_id": "bad",
                    "status": "COMPLETED",
                    "primary_candidate": r"\[-78x^{11}-\dots\]",
                    "glm_ocr_candidate": r"$$-7 8 x^{21}-\& c.$$",
                },
            ]
        }
    ]

    accepted, decisions = accepted_candidate_signatures(experiments)

    assert len(accepted) == 1
    assert [item["block_id"] for item in decisions if item["accepted"]] == [
        "good"
    ]


def test_repair_changes_only_the_continuation_symbol() -> None:
    experiments = [
        {
            "records": [
                {
                    "block_id": "b1",
                    "status": "COMPLETED",
                    "primary_candidate": r"\[-78x^{11}+\dots\]",
                    "glm_ocr_candidate": r"$$-7 8 x^{11}+\& c.$$",
                }
            ]
        }
    ]
    accepted, _ = accepted_candidate_signatures(experiments)

    repaired, operations = repair_markdown(
        r"before $$-78x^{11}+\dots$$ after",
        accepted,
    )

    assert repaired == r"before $$-78x^{11}+\&c.$$ after"
    assert len(operations) == 1
    assert operations[0]["recognized_alphanumeric_changed"] is False


def test_repair_matches_unambiguous_underlined_subformula() -> None:
    experiments = [
        {
            "records": [
                {
                    "block_id": "b2",
                    "status": "COMPLETED",
                    "primary_candidate": (
                        r"\[\underline{*-78x^{11}+\dots}\]"
                    ),
                    "glm_ocr_candidate": r"$$\sqrt{-78x^{11}}+\& c.$$",
                }
            ]
        }
    ]
    accepted, _ = accepted_candidate_signatures(experiments)

    repaired, operations = repair_markdown(
        r"$$long \underline{* - 78x^{11} + \dots} expression$$",
        accepted,
    )

    assert repaired == (
        r"$$long \underline{* - 78x^{11} + \&c.} expression$$"
    )
    assert [item["block_id"] for item in operations] == ["b2"]
