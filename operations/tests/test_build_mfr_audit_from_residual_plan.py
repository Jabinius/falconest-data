from pathlib import Path

from scripts.build_mfr_audit_from_residual_plan import build_audit


def test_build_audit_maps_same_frozen_crop_without_gold(tmp_path: Path) -> None:
    crop_root = tmp_path / "source" / "crops"
    crop_root.mkdir(parents=True)
    (crop_root / "job.png").write_bytes(b"png")
    manifest_path = tmp_path / "source" / "residual-region-crops.json"
    output_path = tmp_path / "audit" / "audit.json"
    plan = {
        "source_sha256": "abc",
        "page_count": 1,
        "region_jobs": [
            {
                "job_id": "job",
                "block_id": "p1-b1",
                "page": 1,
                "role": "residual-formula",
                "bbox_pdf": [1, 2, 3, 4],
                "reasons": ["katex-render-failure"],
                "formula_candidates": [
                    {"kind": "inline", "latex": r"\underline{\text{_____}}"}
                ],
            }
        ],
    }
    manifest = {
        "rendered_regions": [
            {"job_id": "job", "asset": "job.png", "sha256": "def"}
        ]
    }

    audit = build_audit(
        plan,
        manifest,
        plan_path=tmp_path / "plan.json",
        crop_manifest_path=manifest_path,
        output_path=output_path,
    )

    assert audit["mapped_count"] == 1
    assert audit["gold_used"] is False
    assert audit["items"][0]["display"] is False
    assert audit["items"][0]["crop_sha256"] == "def"
    assert (output_path.parent / audit["items"][0]["crop"]).resolve() == (
        crop_root / "job.png"
    ).resolve()
