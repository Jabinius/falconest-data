from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts import run_olmocr_dev_experiment as runner


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    manifest = tmp_path / "subset.json"
    artifact = tmp_path / "adapter.py"
    policy = tmp_path / "policy.json"
    manifest.write_text('{"items": []}\n', encoding="utf-8")
    artifact.write_text("FROZEN = True\n", encoding="utf-8")
    policy.write_text(
        json.dumps(
            {
                "status": "FROZEN_BEFORE_HOLDOUT",
                "holdout_opened": False,
                "candidate": {
                    "framework": "resilient-local-pdf",
                    "version": "1.4.0",
                    "mode": "semantic-first-page-fusion",
                },
                "subset_manifest_sha256": _sha256(manifest),
                "artifacts": [
                    {"path": artifact.name, "sha256": _sha256(artifact)}
                ],
            }
        ),
        encoding="utf-8",
    )
    return manifest, artifact, policy


def test_frozen_holdout_policy_accepts_exact_candidate_and_hashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, _artifact, policy = _fixture(tmp_path)
    monkeypatch.setattr(runner, "PROJECT_ROOT", tmp_path)
    result = runner.validate_frozen_policy(
        policy,
        manifest,
        framework="resilient-local-pdf",
        version="1.4.0",
        mode="semantic-first-page-fusion",
    )
    assert result["holdout_opened"] is False


def test_frozen_holdout_policy_rejects_artifact_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, artifact, policy = _fixture(tmp_path)
    monkeypatch.setattr(runner, "PROJECT_ROOT", tmp_path)
    artifact.write_text("FROZEN = False\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="artifact hash mismatch"):
        runner.validate_frozen_policy(
            policy,
            manifest,
            framework="resilient-local-pdf",
            version="1.4.0",
            mode="semantic-first-page-fusion",
        )


def test_frozen_holdout_policy_rejects_candidate_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, _artifact, policy = _fixture(tmp_path)
    monkeypatch.setattr(runner, "PROJECT_ROOT", tmp_path)
    with pytest.raises(RuntimeError, match="does not match frozen policy"):
        runner.validate_frozen_policy(
            policy,
            manifest,
            framework="resilient-local-pdf",
            version="1.3.0",
            mode="semantic-first-page-fusion",
        )
