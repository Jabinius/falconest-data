from __future__ import annotations

import json
from pathlib import Path

from scripts.recover_failed_short_paths import _short_input_name, recover


def test_short_input_name_is_ascii_hash_and_preserves_suffix(
    tmp_path: Path,
) -> None:
    source = tmp_path / (
        "book_en_国外数学教材-数论-Melvyn B. Nathanson—"
        "Elementary Methods in Number Theory_0100.pdf"
    )
    source.write_bytes(b"%PDF-1.4\nsame source bytes\n%%EOF")

    name = _short_input_name(source)

    assert name.startswith("source-")
    assert name.endswith(".pdf")
    assert name.isascii()
    assert len(name) == len("source-") + 16 + len(".pdf")


def test_recovery_can_use_an_isolated_short_work_root(tmp_path: Path) -> None:
    primary_path = tmp_path / "primary.json"
    recovery_root = tmp_path / "recovery-metadata"
    work_root = tmp_path / "w"
    merged_path = tmp_path / "merged.json"
    primary_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "status": "COMPLETED",
                "framework": "mineru",
                "version": "3.4.4",
                "mode": "hybrid-high",
                "elapsed_seconds": 1.0,
                "records": [],
            }
        ),
        encoding="utf-8",
    )

    result = recover(
        primary_path,
        recovery_root,
        merged_path,
        per_document_timeout=1,
        work_root=work_root,
    )

    assert result["status"] == "COMPLETED"
    assert result["recovery_work_root"] == str(work_root.resolve())
    assert result["policy"]["short_work_root_used"] is True
    recovery = json.loads(
        (recovery_root / "experiment.json").read_text(encoding="utf-8")
    )
    assert recovery["work_root"] == str(work_root.resolve())
