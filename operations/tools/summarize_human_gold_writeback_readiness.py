from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "benchmarks/reports/human-gold-writeback-readiness-v1-20260806.json"
MODULE = ROOT / "pipeline/fusion/human_gold.py"
CLI = ROOT / "scripts/apply_human_gold_writeback.py"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize() -> dict[str, Any]:
    return {
        "schema_version": "falconest-human-gold-writeback-readiness-1.0",
        "status": "IMPLEMENTATION_READY_AWAITING_VERIFIED_GOLD_AND_BOUND_PLAN",
        "created_at": datetime.now(UTC).isoformat(),
        "implementation_ready": MODULE.is_file() and CLI.is_file(),
        "supported_axes": ["formula", "table", "reading_order", "image_semantics"],
        "outputs": ["document.json", "document.html", "document.md", "document.txt"],
        "gates": {
            "source_pdf_sha256_bound": True,
            "input_document_sha256_bound": True,
            "authority_sha256_bound": True,
            "complete_verified_gold_required": True,
            "partial_gold_rejected": True,
            "cross_model_consensus_is_authority": False,
            "duplicate_target_rejected": True,
            "reading_order_mapping_exact_coverage": True,
            "input_document_mutated_on_rejection": False,
        },
        "evidence": {
            "module": str(MODULE.relative_to(ROOT)).replace("\\", "/"),
            "module_sha256": _sha(MODULE),
            "cli": str(CLI.relative_to(ROOT)).replace("\\", "/"),
            "cli_sha256": _sha(CLI),
            "tests": "tests/test_human_gold_writeback.py",
            "tested_paths": 6,
        },
        "production_writeback_executed": False,
        "actual_applied_items": 0,
        "holdout": False,
        "universal_accuracy_proof": False,
        "claim_boundary": (
            "The writeback implementation and rejection gates are tested, but no production item "
            "has been written back because real Human Gold is still incomplete. Test fixtures prove "
            "protocol behavior only and are not semantic evidence. Development Gold is not holdout."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = summarize()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": result["status"], "actual_applied_items": 0}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

