#!/usr/bin/env python3
"""Freeze the eight OOF-selected development pages before actual runtime measurement."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(source_manifest_path: Path, policy_report_path: Path) -> dict[str, Any]:
    source_manifest_path = source_manifest_path.resolve()
    policy_report_path = policy_report_path.resolve()
    source = read(source_manifest_path)
    policy = read(policy_report_path)
    if policy.get("status") != "DEVELOPMENT_OOF_PREROUTER_DIAGNOSTIC_NOT_PROMOTED":
        raise ValueError("unexpected pre-router policy report")
    if policy.get("holdout") is not False or policy.get("promoted") is not False:
        raise ValueError("pre-router policy must remain development-only and unpromoted")
    selected = [str(value) for value in policy.get("policy", {}).get("selected_page_ids", [])]
    slots = int(policy.get("budget", {}).get("specialist_page_slots") or 0)
    if len(selected) != slots or slots != 8 or len(set(selected)) != len(selected):
        raise ValueError("expected eight unique, budget-capped selected pages")
    by_id = {str(item["id"]): item for item in source.get("items", [])}
    if any(page_id not in by_id for page_id in selected):
        raise ValueError("selected page is absent from source manifest")
    items = [by_id[page_id] for page_id in selected]
    if any(item.get("split") != "dev" for item in items):
        raise ValueError("selected runtime pages must remain development pages")
    return {
        "schema_version": "falconest-budgeted-structure-runtime-manifest-1.0",
        "status": "FROZEN_BEFORE_ACTUAL_SELECTED_PAGE_RUNTIME",
        "created_at": datetime.now(UTC).isoformat(),
        "dataset": source.get("dataset"),
        "selection": {
            "method": "descending fixed out-of-fold predicted MinerU gain under proportional budget",
            "source_policy_report": str(policy_report_path),
            "source_policy_report_sha256": sha(policy_report_path),
            "source_manifest": str(source_manifest_path),
            "source_manifest_sha256": sha(source_manifest_path),
            "selected_count": len(items),
            "selected_ids": selected,
            "gold_used_at_inference": False,
            "gold_used_for_development_weight_fitting": True,
            "holdout": False,
            "selection_frozen_before_runtime_measurement": True,
        },
        "items": items,
        "claim_boundary": (
            "This freezes eight development pages for actual selected-page runtime measurement. "
            "It is not a holdout, does not change the OOF policy, and does not prove quality "
            "generalization or a 100-page runtime."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--policy-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite frozen manifest: {args.output}")
    result = freeze(args.source_manifest, args.policy_report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": result["status"], "items": len(result["items"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
