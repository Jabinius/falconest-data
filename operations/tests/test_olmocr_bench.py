from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline.validation.olmocr_bench import evaluate_subset


class FakeOfficialTest:
    def __init__(self, data: dict[str, object]) -> None:
        self.expected = str(data["text"])

    def run(self, content: str) -> tuple[bool, str]:
        passed = self.expected in content
        return passed, "" if passed else "not found"


def _fake_upstream(tmp_path: Path) -> Path:
    root = tmp_path / "upstream"
    for relative in (
        "olmocr/bench/tests.py",
        "olmocr/bench/table_parsing.py",
        "olmocr/bench/katex/render.py",
        "olmocr/bench/katex/katex.min.js",
        "olmocr/bench/katex/katex.min.css",
        "olmocr/repeatdetect.py",
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(relative, encoding="utf-8")
    return root


def _manifest(tmp_path: Path) -> Path:
    path = tmp_path / "subset.json"
    path.write_text(
        json.dumps(
            {
                "dataset": {"name": "test/bench", "revision": "fixed"},
                "items": [
                    {
                        "id": "dev-page",
                        "category": "text",
                        "split": "dev",
                        "local_path": "pdfs/text/dev.pdf",
                        "tests": [
                            {
                                "id": "dev-present",
                                "type": "present",
                                "checked": "verified",
                                "text": "expected",
                            }
                        ],
                    },
                    {
                        "id": "holdout-page",
                        "category": "text",
                        "split": "holdout",
                        "local_path": "pdfs/text/holdout.pdf",
                        "tests": [
                            {
                                "id": "holdout-present",
                                "type": "present",
                                "checked": "verified",
                                "text": "secret",
                            }
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_olmocr_bench_fails_closed_for_missing_output(tmp_path: Path) -> None:
    report = evaluate_subset(
        _manifest(tmp_path),
        tmp_path / "outputs",
        upstream_root=_fake_upstream(tmp_path),
        test_loader=FakeOfficialTest,
    )
    assert report["summary"]["expected_pages"] == 1
    assert report["summary"]["missing_page_count"] == 1
    assert report["summary"]["failed"] == 1
    assert report["summary"]["score"] == 0.0
    assert report["results"][0]["explanation"] == "MISSING_OUTPUT"


def test_olmocr_bench_uses_strict_utf8_and_official_test_contract(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path)
    upstream = _fake_upstream(tmp_path)
    outputs = tmp_path / "outputs"
    output = outputs / "pdfs" / "text" / "dev.md"
    output.parent.mkdir(parents=True)
    output.write_text("The expected phrase.", encoding="utf-8")

    passed = evaluate_subset(
        manifest,
        outputs,
        upstream_root=upstream,
        test_loader=FakeOfficialTest,
    )
    assert passed["summary"]["score"] == 1.0
    assert passed["summary"]["verified"]["score"] == 1.0

    output.write_bytes(b"\xff\xfe")
    invalid = evaluate_subset(
        manifest,
        outputs,
        upstream_root=upstream,
        test_loader=FakeOfficialTest,
    )
    assert invalid["summary"]["invalid_utf8_page_count"] == 1
    assert invalid["summary"]["failed"] == 1


def test_olmocr_holdout_requires_explicit_unlock(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Frozen holdout evaluation is locked"):
        evaluate_subset(
            _manifest(tmp_path),
            tmp_path / "outputs",
            split="holdout",
            upstream_root=_fake_upstream(tmp_path),
            test_loader=FakeOfficialTest,
        )
