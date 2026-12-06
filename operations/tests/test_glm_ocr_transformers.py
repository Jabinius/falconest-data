from pathlib import Path

from scripts.run_glm_ocr_transformers import strip_markdown_fence
from scripts.run_glm_ocr_transformers import verify_model_manifest
from scripts.run_glm_ocr_formula_crops import normalized_bbox_to_pixels


def test_strip_markdown_fence_preserves_visible_content() -> None:
    assert strip_markdown_fence("```markdown\nA $x^2$\n```") == "A $x^2$"
    assert strip_markdown_fence("plain text") == "plain text"


def test_verify_model_manifest_checks_all_files(tmp_path: Path) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    weight = model_dir / "model.safetensors"
    weight.write_bytes(b"weight")
    import hashlib
    import json

    digest = hashlib.sha256(b"weight").hexdigest()
    manifest = {
        "status": "VERIFIED",
        "model_id": "zai-org/GLM-OCR",
        "revision": "ca5d8b3e287e52589e37c28385d9655ee4372f9d",
        "integrity": "verified",
        "weight": {
            "file": "model.safetensors",
            "size_bytes": 6,
            "sha256": digest,
        },
        "files": [
            {
                "path": "model.safetensors",
                "size_bytes": 6,
                "sha256": digest,
            }
        ],
    }
    (model_dir / "download-manifest.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    verified = verify_model_manifest(model_dir)

    assert verified["revision"].startswith("ca5d8b3e")


def test_normalized_bbox_to_pixels_clamps_padding() -> None:
    assert normalized_bbox_to_pixels(
        [0, 100, 1000, 900],
        2000,
        1000,
        padding=12,
    ) == (0, 88, 2000, 912)
