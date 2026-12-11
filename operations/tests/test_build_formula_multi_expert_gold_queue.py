from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "build_formula_multi_expert_gold_queue.py"
)
SPEC = importlib.util.spec_from_file_location("formula_blind_queue", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_builds_source_blind_frozen_queue(tmp_path: Path) -> None:
    MODULE.ROOT = tmp_path
    diagnostics = tmp_path / "diagnostics"
    crop_dir = diagnostics / "crops"
    crop_dir.mkdir(parents=True)
    items = []
    rendered = []
    for index in range(13):
        job_id = f"p{index + 1:04d}-residual-formula-p{index + 1}-b1"
        crop = crop_dir / f"{job_id}.png"
        crop.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([index]))
        digest = hashlib.sha256(crop.read_bytes()).hexdigest()
        rendered.append(
            {
                "job_id": job_id,
                "role": "residual-formula",
                "asset": crop.name,
                "sha256": digest,
                "pixel_width": 100,
                "pixel_height": 40,
            }
        )
        items.append(
            {
                "job_id": job_id,
                "block_id": f"p{index + 1}-b1",
                "page": index + 1,
                "kind": "block",
                "source_latex": f"x_{index}",
                "source_structural_risks": [],
                "experts": {
                    "paddleocr_vl_1_6": {
                        "candidate_latex": f"p_{index}",
                        "strict_katex_valid": True,
                    },
                    "unimernet_small": {
                        "candidate_latex": f"u_{index}",
                        "strict_katex_valid": True,
                    },
                    "pp_formulanet_plus_m": {
                        "candidate_latex": f"m_{index}",
                        "strict_katex_valid": False,
                    },
                },
                "deterministic_candidate": None,
            }
        )
    consensus = tmp_path / "consensus.json"
    crop_manifest = diagnostics / "residual-region-crops.json"
    _write(
        consensus,
        {
            "summary": {
                "jobs_with_any_two_expert_near_consensus": 3,
                "jobs_without_near_consensus": 10,
            },
            "items": items,
        },
    )
    _write(
        crop_manifest,
        {
            "source_sha256": "source-sha",
            "rendered_regions": rendered,
        },
    )
    output = tmp_path / "queue"
    MODULE.build(consensus, crop_manifest, output, blinding_key="fixed-secret")

    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    sealed = json.loads(
        (output / "sealed-candidate-map.json").read_text(encoding="utf-8")
    )
    review_html = (output / "review.html").read_text(encoding="utf-8")
    assert manifest["counts"] == {
        "items": 13,
        "candidates": 52,
        "near_consensus_items": 3,
        "no_near_consensus_items": 10,
    }
    assert manifest["score_eligible"] is False
    assert manifest["automatic_replacement_allowed"] is False
    assert manifest["review_policy"]["independent_reviewers_required"] == 2
    assert hashlib.sha256(
        (output / "sealed-candidate-map.json").read_bytes()
    ).hexdigest() == manifest["sealed_candidate_map_sha256"]
    public = json.dumps(manifest, ensure_ascii=False) + review_html
    assert "paddleocr_vl_1_6" not in public
    assert "unimernet_small" not in public
    assert "pp_formulanet_plus_m" not in public
    assert "paddleocr_vl_1_6" in json.dumps(sealed)
    assert all(item["crop_sha256"] for item in manifest["items"])


def test_duplicate_latex_is_one_blinded_candidate() -> None:
    rows = MODULE._candidate_rows(
        {
            "source_latex": "x+y",
            "source_structural_risks": [],
            "deterministic_candidate": None,
            "experts": {
                "expert_a": {"candidate_latex": "x+y"},
                "expert_b": {"candidate_latex": "x-y"},
            },
        }
    )
    assert len(rows) == 2
    shared = next(row for row in rows if row["latex"] == "x+y")
    assert shared["sources"] == ["baseline", "expert_a"]
