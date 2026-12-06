from __future__ import annotations

import json
from pathlib import Path

from scripts.open_olmocr_holdout_as_diagnostic import derive


def test_opened_holdout_is_irreversibly_labeled_diagnostic(tmp_path: Path) -> None:
    source = tmp_path / "subset.json"
    seal = tmp_path / "seal.json"
    output = tmp_path / "diagnostic.json"
    source.write_text(
        json.dumps(
            {
                "dataset": {"name": "fixture"},
                "items": [
                    {
                        "id": "held-page",
                        "split": "holdout",
                        "type_counts": {"present": 1},
                    },
                    {"id": "dev-page", "split": "dev"},
                ],
            }
        ),
        encoding="utf-8",
    )
    seal.write_text(
        json.dumps(
            {
                "status": "SEALED_FAILED_ACCEPTANCE",
                "summary": {"expected_pages": 1},
            }
        ),
        encoding="utf-8",
    )
    result = derive(source, seal, output)
    assert result["status"] == "OPENED_DIAGNOSTIC_NOT_HOLDOUT"
    assert result["holdout"] is False
    assert result["promotion_eligible"] is False
    assert result["selection"]["holdout_count"] == 0
    assert result["items"][0]["original_split"] == "holdout"
    assert result["items"][0]["diagnostic_only"] is True
