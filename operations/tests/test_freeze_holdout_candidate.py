from __future__ import annotations

import json
from pathlib import Path

import pytest

import scripts.freeze_holdout_candidate as candidate_freezer


def _strategy(path: Path, *, opened: bool = False) -> Path:
    path.write_text(
        json.dumps(
            {
                "status": "FROZEN_AWAITING_PREDICTIONS",
                "gold_opened": opened,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_candidate_freeze_hashes_code_and_rejects_secret_components(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(candidate_freezer, "ROOT", tmp_path)
    (tmp_path / "pipeline").mkdir()
    (tmp_path / "pipeline/a.py").write_text("VALUE = 1\n", encoding="utf-8")
    strategy = _strategy(tmp_path / "strategy.json")
    output = tmp_path / "candidate.json"
    result = candidate_freezer.freeze(
        strategy,
        output,
        "resilient-local-pdf",
        "1.7.0",
        "adaptive-document-type-route",
        ["container_digest=sha256:abc", "gpu=local-test"],
        include=("pipeline/**/*.py",),
    )
    assert result["status"] == "CANDIDATE_FROZEN_AWAITING_PREDICTIONS"
    assert result["candidate"]["implementation_file_count"] == 1
    assert len(result["candidate"]["implementation_aggregate_sha256"]) == 64
    assert result["candidate"]["runtime_components"]["container_digest"] == "sha256:abc"
    assert result["gold_opened"] is False
    assert result["predictions_generated"] is False
    assert "benchmark Gold payloads" in result["excluded_from_hashing"]

    with pytest.raises(ValueError, match="Secret-like"):
        candidate_freezer.freeze(
            strategy,
            tmp_path / "rejected.json",
            "framework",
            "1",
            "mode",
            ["access_key_secret=do-not-store"],
            include=("pipeline/**/*.py",),
        )


def test_candidate_freeze_rejects_opened_gold_and_overwrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(candidate_freezer, "ROOT", tmp_path)
    (tmp_path / "pipeline").mkdir()
    (tmp_path / "pipeline/a.py").write_text("VALUE = 1\n", encoding="utf-8")
    strategy = _strategy(tmp_path / "strategy.json")
    output = tmp_path / "candidate.json"
    candidate_freezer.freeze(strategy, output, "f", "1", "m", [], include=("pipeline/**/*.py",))
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        candidate_freezer.freeze(strategy, output, "f", "1", "m", [], include=("pipeline/**/*.py",))

    opened = _strategy(tmp_path / "opened.json", opened=True)
    with pytest.raises(ValueError, match="Gold must remain unopened"):
        candidate_freezer.freeze(opened, tmp_path / "other.json", "f", "1", "m", [], include=("pipeline/**/*.py",))
