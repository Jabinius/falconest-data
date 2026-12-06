from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts import download_infinity_parser2_flash as downloader
from scripts.explore_olmocr_page_router import (
    FEATURES,
    best_stump,
    candidate_thresholds,
    choose_profile,
)
from scripts.run_infinity_olmocr_dev import (
    json_to_markdown,
    load_official_postprocessor,
    strip_markdown_fence,
)


def test_json_to_markdown_matches_official_list_contract() -> None:
    markdown, structured, complete = json_to_markdown(
        """```json
        [
          {"category": "header", "text": "remove me"},
          {"category": "title", "text": "# Title"},
          {"category": "formula", "text": "$x^2$"},
          {"category": "footer", "text": "remove me too"}
        ]
        ```"""
    )

    assert complete is True
    assert markdown == "# Title\n\n$x^2$"
    assert '"category": "formula"' in structured


def test_json_object_is_not_silently_reinterpreted() -> None:
    markdown, structured, complete = json_to_markdown(
        '{"category": "text", "text": "content"}'
    )
    assert complete is False
    assert markdown == structured
    assert '"content"' in markdown


def test_strip_markdown_fence() -> None:
    assert strip_markdown_fence("```markdown\n# Title\n```") == "# Title"


def test_official_postprocessor_is_loaded_from_pinned_source_shape(
    tmp_path: Path,
) -> None:
    source = tmp_path / "Infinity-Parser2"
    eval_dir = source / "evaluation" / "olmocr-bench"
    package_dir = source / "infinity_parser2"
    eval_dir.mkdir(parents=True)
    package_dir.mkdir()
    (eval_dir / "utils.py").write_text(
        """
def convert_latex_in_markdown(text):
    return text.replace("\\\\alpha", "α")

def apply_synonym_map(text):
    return text.replace("–", "-")

def latex_formula_normalization(text, category):
    return f"{category}:{text}"
""",
        encoding="utf-8",
    )
    (package_dir / "prompts.py").write_text("PROMPT_DOC2JSON = 'fixed'\n")

    postprocess, hashes = load_official_postprocessor(tmp_path)
    assert postprocess(r"\alpha–x", "tables") == "α-x"
    assert postprocess("x", "arxiv_math") == "arxiv_math:x"
    assert len(hashes) == 2
    assert all(len(value) == 64 for value in hashes.values())


def test_range_download_reassembles_prefix_and_exact_ranges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    header = (2).to_bytes(8, "little") + b"{}"
    payload = bytes(range(251)) * 10_000
    full_weight = header + payload
    prefix = tmp_path / "prefix.incomplete"
    prefix.write_bytes(full_weight[:400_000])
    weight = tmp_path / "model.safetensors"
    requested_ranges: list[tuple[int, int]] = []

    monkeypatch.setattr(downloader, "EXPECTED_WEIGHT_BYTES", len(full_weight))
    monkeypatch.setattr(
        downloader,
        "EXPECTED_WEIGHT_SHA256",
        hashlib.sha256(full_weight).hexdigest(),
    )

    def fake_download_range(
        *, url: str, part_path: Path, start: int, end: int, attempts: int = 5
    ) -> Path:
        assert url == "https://example.invalid/model.safetensors"
        requested_ranges.append((start, end))
        part_path.write_bytes(full_weight[start : end + 1])
        return part_path

    monkeypatch.setattr(downloader, "download_range", fake_download_range)
    downloader.range_download(
        url="https://example.invalid/model.safetensors",
        resume_from=prefix,
        weight=weight,
        parallel=2,
        chunk_mib=1,
    )

    assert weight.read_bytes() == full_weight
    assert requested_ranges == [
        (400_000, 1_448_575),
        (1_448_576, 2_497_151),
        (2_497_152, len(full_weight) - 1),
    ]


def test_range_download_rejects_non_safetensors_prefix(tmp_path: Path) -> None:
    prefix = tmp_path / "bad.incomplete"
    prefix.write_bytes(b"not-a-safetensors-prefix")

    with pytest.raises(RuntimeError, match="not a Safetensors"):
        downloader.validate_safetensors_prefix(prefix)


def test_router_thresholds_include_constant_routes() -> None:
    assert candidate_thresholds([2.0, 4.0]) == [1.0, 3.0, 5.0]


def test_router_stump_uses_only_numeric_source_features() -> None:
    low_features = {feature: 0.0 for feature in FEATURES}
    high_features = dict(low_features)
    low_features["file_bytes"] = 10.0
    high_features["file_bytes"] = 100.0
    rows = [
        {
            "features": low_features,
            "total_tests": 5,
            "passed_by_profile": {"a": 5, "b": 0},
        },
        {
            "features": high_features,
            "total_tests": 5,
            "passed_by_profile": {"a": 0, "b": 5},
        },
    ]

    rule = best_stump(rows, ["a", "b"], {"a": 1.0, "b": 2.0})

    assert rule["training_passed"] == 10
    assert choose_profile(rule, rows[0]) == "a"
    assert choose_profile(rule, rows[1]) == "b"
