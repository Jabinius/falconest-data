from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import scripts.score_xfund_holdout_matrix_once as matrix_scorer


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _run(root: Path, run_id: str, text: str) -> Path:
    run = root / run_id
    _write(
        run / "run.json",
        {
            "run_id": run_id,
            "framework": "test",
            "version": "1",
            "mode": "m",
            "status": "COMPLETED",
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T00:00:01+00:00",
            "elapsed_seconds": 1,
        },
    )
    _write(run / "document.json", {"source": {"page_count": 1}, "blocks": [{"page": 1, "type": "paragraph", "text": text}]})
    _write(run / "validation/report.json", {"summary": {"pass": 1, "warn": 0, "fail": 0}})
    (run / "document.html").write_text(f"<p>{text}</p>", encoding="utf-8")
    return run


def test_matrix_opens_gold_once_and_applies_prefrozen_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matrix_scorer, "ROOT", tmp_path)
    strategy = tmp_path / "strategy.json"
    _write(
        strategy,
        {
            "status": "FROZEN_AWAITING_PREDICTIONS",
            "gold_opened": False,
            "pages": 1,
            "acceptance_contract": {
                "frozen_before_predictions": True,
                "minimum_strict_span_recall": 0.60,
                "minimum_fuzzy_90_span_recall": 0.65,
                "maximum_wall_seconds": 10,
                "required_represented_pages": 1,
                "maximum_unicode_replacement_characters": 0,
                "reference_candidate": "reference",
                "test_candidate": "candidate",
                "strict_span_noninferiority_margin": 0.02,
            },
        },
    )
    access = tmp_path / "access.json"
    _write(access, {"status": "UNOPENED", "events": []})
    run_a = _run(tmp_path, "run-a", "Hallo Welt")
    run_b = _run(tmp_path, "run-b", "Hallo Welt")
    entries = []
    for name, run in (("reference", run_a), ("candidate", run_b)):
        seal = tmp_path / f"seal-{name}.json"
        _write(
            seal,
            {
                "status": "SEALED_READY_FOR_ONE_TIME_GOLD_OPEN",
                "strategy_sha256": hashlib.sha256(strategy.read_bytes()).hexdigest(),
                "run_root": matrix_scorer._relative(run),
                "gold_access_log_sha256_before_open": hashlib.sha256(access.read_bytes()).hexdigest(),
                "wall_seconds": 1.2,
            },
        )
        entries.append((name, seal, run))
    gold = tmp_path / "gold.json"
    _write(
        gold,
        {
            "status": "SEALED_NOT_OPENED_FOR_SCORING",
            "opened_for_scoring": False,
            "pages": [{"page": 1, "language": "de", "official_record": {"document": [{"id": 1, "text": "Hallo Welt"}]}}],
        },
    )
    output = tmp_path / "score.json"
    report = matrix_scorer.score_matrix(strategy, gold, access, entries, output)
    assert report["status"] == "ACCEPTANCE_PASSED_XFUND_TEXT_SCOPE_ONLY"
    assert report["comparison"]["noninferiority_passed"] is True
    assert report["comparison"]["test_acceptance_passed"] is True
    assert report["full_richtext_score_eligible"] is False
    assert report["rescoring_allowed"] is False
    with pytest.raises(ValueError, match="already opened"):
        matrix_scorer.score_matrix(strategy, gold, access, entries, tmp_path / "score-2.json")
