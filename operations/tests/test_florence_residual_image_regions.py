from __future__ import annotations

import importlib.util
from pathlib import Path

from pipeline.util import sha256_file


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_florence_residual_image_regions.py"
SPEC = importlib.util.spec_from_file_location("florence_residual_regions", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def test_select_inputs_only_uses_image_residuals_and_verifies_hash(tmp_path: Path) -> None:
    crop_root = tmp_path / "crops"
    crop_root.mkdir()
    image = crop_root / "image.png"
    image.write_bytes(b"safe-image-bytes")
    manifest = {
        "rendered_regions": [
            {
                "job_id": "image-job",
                "block_id": "image-block",
                "page": 2,
                "role": "residual-image-semantics",
                "asset": image.name,
                "sha256": sha256_file(image),
                "bbox_pdf": [1, 2, 3, 4],
            },
            {
                "job_id": "formula-job",
                "role": "residual-formula",
                "asset": image.name,
                "sha256": sha256_file(image),
            },
        ]
    }
    selected = MODULE.select_inputs(manifest, tmp_path / "residual-region-crops.json")
    assert [item["job_id"] for item in selected] == ["image-job"]
    assert "reference_candidate" not in selected[0]
