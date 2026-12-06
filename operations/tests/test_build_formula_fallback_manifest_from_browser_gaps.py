from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_formula_fallback_manifest_from_browser_gaps import build


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


class FormulaFallbackManifestFromBrowserGapsTest(unittest.TestCase):
    def test_selects_only_cross_browser_gaps_and_verifies_assets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            asset = root / "formula.png"
            asset.write_bytes(b"png-test")
            digest = hashlib.sha256(asset.read_bytes()).hexdigest()
            source = root / "source.json"
            _write(source, {
                "source_pdf": "source.pdf", "source_sha256": "pdfhash", "dpi": 300,
                "records": [
                    {"block_id": "p2-b3", "page": 2, "asset": asset.name, "sha256": digest,
                     "pixel_width": 10, "pixel_height": 4},
                    {"block_id": "not-selected", "page": 3, "asset": asset.name, "sha256": digest,
                     "pixel_width": 10, "pixel_height": 4},
                ],
            })
            audit = root / "audit.json"
            _write(audit, {
                "gates": {"every_formula_block_has_katex_or_source_fallback": False},
                "browsers": [
                    {"structure": {"formulaPresentationGaps": [{"id": "p2-b3"}]}},
                    {"structure": {"formulaPresentationGaps": [{"id": "p2-b3"}]}},
                ],
            })
            result = build(source, audit, root / "out")
            self.assertEqual(result["asset_count"], 1)
            self.assertEqual(result["records"][0]["block_id"], "p2-b3")
            self.assertFalse(result["gold_used"])
            self.assertTrue((root / "out" / "formula.png").is_file())

    def test_rejects_browser_disagreement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.json"
            _write(source, {"records": []})
            audit = root / "audit.json"
            _write(audit, {
                "gates": {"every_formula_block_has_katex_or_source_fallback": False},
                "browsers": [
                    {"structure": {"formulaPresentationGaps": [{"id": "a"}]}},
                    {"structure": {"formulaPresentationGaps": [{"id": "b"}]}},
                ],
            })
            with self.assertRaisesRegex(ValueError, "disagree"):
                build(source, audit, root / "out")


if __name__ == "__main__":
    unittest.main()
