from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import scripts.score_xfund_holdout_once as holdout_scorer
import scripts.seal_holdout_predictions as prediction_sealer


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    monkeypatch.setattr(prediction_sealer, "ROOT", tmp_path)
    monkeypatch.setattr(holdout_scorer, "ROOT", tmp_path)
    strategy = tmp_path / "strategy.json"
    _write(strategy, {"status": "FROZEN_AWAITING_PREDICTIONS", "gold_opened": False, "pages": 1})
    candidate = tmp_path / "candidate.json"
    _write(
        candidate,
        {
            "status": "CANDIDATE_FROZEN_AWAITING_PREDICTIONS",
            "gold_opened": False,
            "strategy_sha256": hashlib.sha256(strategy.read_bytes()).hexdigest(),
        },
    )
    access = tmp_path / "access.json"
    _write(access, {"status": "UNOPENED", "events": []})
    run = tmp_path / "run"
    _write(
        run / "run.json",
        {
            "run_id": "run-1",
            "framework": "test",
            "version": "1",
            "mode": "m",
            "status": "COMPLETED",
            "source_sha256": "source",
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T00:00:01+00:00",
            "elapsed_seconds": 1,
        },
    )
    _write(
        run / "document.json",
        {
            "source": {"page_count": 1},
            "blocks": [{"id": "p1-b1", "page": 1, "type": "paragraph", "text": "Hallo Welt"}],
        },
    )
    _write(run / "validation/report.json", {"summary": {"pass": 1, "warn": 0, "fail": 0}})
    (run / "document.html").write_text("<p>Hallo Welt</p>", encoding="utf-8")
    (run / "document.md").write_text("Hallo Welt", encoding="utf-8")
    (run / "document.txt").write_text("Hallo Welt", encoding="utf-8")
    resource = tmp_path / "resource.json"
    _write(resource, {"runtime": {"wall_seconds": 1.2, "timeout_seconds": 10}})
    gold = tmp_path / "gold.json"
    _write(
        gold,
        {
            "status": "SEALED_NOT_OPENED_FOR_SCORING",
            "opened_for_scoring": False,
            "pages": [
                {
                    "page": 1,
                    "language": "de",
                    "official_record": {"document": [{"id": 1, "text": "Hallo Welt", "label": "question"}]},
                }
            ],
        },
    )
    return {"strategy": strategy, "candidate": candidate, "access": access, "run": run, "resource": resource, "gold": gold}


def test_predictions_must_be_sealed_before_one_time_score(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _fixture(tmp_path, monkeypatch)
    seal_path = tmp_path / "prediction-seal.json"
    seal = prediction_sealer.seal(
        paths["strategy"], paths["candidate"], paths["run"], paths["resource"], paths["access"], seal_path
    )
    assert seal["status"] == "SEALED_READY_FOR_ONE_TIME_GOLD_OPEN"
    assert seal["pages"] == seal["represented_pages"] == 1
    assert seal["gold_opened"] is False
    assert len(seal["artifact_aggregate_sha256"]) == 64

    score_path = tmp_path / "score.json"
    report = holdout_scorer.score(seal_path, paths["gold"], paths["access"], paths["run"], score_path)
    assert report["status"] == "SEALED_HOLDOUT_SCORED_ONCE"
    assert report["result"]["overall"]["strict_span_recall"] == 1.0
    assert report["rescoring_allowed"] is False
    assert report["acceptance_decision"] == "NOT_DEFINED_BEFORE_SCORE"
    access = json.loads(paths["access"].read_text(encoding="utf-8"))
    assert access["status"] == "SCORING_COMPLETED_NO_RESCORE"
    assert access["events"][0]["status"] == "SCORING_COMPLETED"
    with pytest.raises(ValueError, match="already opened"):
        holdout_scorer.score(seal_path, paths["gold"], paths["access"], paths["run"], tmp_path / "score-2.json")


def test_prediction_seal_rejects_gold_access_and_missing_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _fixture(tmp_path, monkeypatch)
    _write(paths["access"], {"status": "OPENED", "events": [{"event": "GOLD_OPENED_FOR_SCORING"}]})
    with pytest.raises(ValueError, match="not empty"):
        prediction_sealer.seal(
            paths["strategy"], paths["candidate"], paths["run"], paths["resource"], paths["access"], tmp_path / "seal.json"
        )
