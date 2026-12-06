from scripts.build_deterministic_formula_repair_candidates import build_candidates


def test_build_candidates_only_emits_changed_syntax_repairs() -> None:
    plan = {
        "region_jobs": [
            {
                "job_id": "blank",
                "block_id": "p1-b1",
                "page": 1,
                "role": "residual-formula",
                "formula_candidates": [
                    {"kind": "inline", "latex": r"\underline{\text{_____}}"}
                ],
            },
            {
                "job_id": "balanced",
                "block_id": "p1-b2",
                "page": 1,
                "role": "residual-formula",
                "formula_candidates": [{"kind": "display", "latex": "x+y"}],
            },
        ]
    }

    candidates = build_candidates(plan)

    assert len(candidates) == 1
    assert candidates[0]["candidate_latex"] == r"\underline{\text{\_\_\_\_\_}}"
    assert candidates[0]["semantic_content_added"] is False
    assert candidates[0]["automatic_selection"] is False
