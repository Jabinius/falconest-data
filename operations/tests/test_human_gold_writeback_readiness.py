from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/reports/human-gold-writeback-readiness-v1-20260806.json"


def test_writeback_readiness_is_four_axis_hash_bound_and_not_fake_success() -> None:
    value = json.loads(REPORT.read_text(encoding="utf-8", errors="strict"))
    assert value["status"] == "IMPLEMENTATION_READY_AWAITING_VERIFIED_GOLD_AND_BOUND_PLAN"
    assert value["implementation_ready"] is True
    assert value["supported_axes"] == ["formula", "table", "reading_order", "image_semantics"]
    assert value["production_writeback_executed"] is False
    assert value["actual_applied_items"] == 0
    assert value["universal_accuracy_proof"] is False
    assert value["gates"]["complete_verified_gold_required"] is True
    assert value["gates"]["cross_model_consensus_is_authority"] is False
    assert value["gates"]["partial_gold_rejected"] is True
    for key in ("module", "cli"):
        path = ROOT / value["evidence"][key]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == value["evidence"][f"{key}_sha256"]

