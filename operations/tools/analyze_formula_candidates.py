from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
KATEX_VALIDATOR = PROJECT_ROOT / "scripts" / "katex_validate.js"


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _katex_validate(
    values: list[dict[str, str]],
    *,
    node_executable: str,
) -> tuple[str, dict[str, dict[str, Any]]]:
    completed = subprocess.run(
        [node_executable, str(KATEX_VALIDATOR)],
        input=json.dumps(values, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
        timeout=120,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"KaTeX validator failed ({completed.returncode}): "
            f"{completed.stderr.strip()}"
        )
    payload = json.loads(completed.stdout)
    return str(payload["katex_version"]), {
        str(item["id"]): item for item in payload["results"]
    }


def analyze(
    documents_root: Path,
    *,
    node_executable: str,
) -> dict[str, Any]:
    pairs: list[dict[str, Any]] = []
    validation_inputs: list[dict[str, str]] = []
    for document_path in sorted(documents_root.glob("*/document.json")):
        document = _read_json(document_path)
        document_id = document_path.parent.name
        for block in document.get("blocks", []):
            if not isinstance(block, dict) or block.get("type") != "formula":
                continue
            alternatives = block.get("candidate_alternatives")
            if not isinstance(alternatives, list):
                continue
            for alternative_index, alternative in enumerate(alternatives):
                if (
                    not isinstance(alternative, dict)
                    or alternative.get("type") != "formula"
                    or not isinstance(alternative.get("value"), str)
                ):
                    continue
                pair_id = (
                    f"{document_id}:{block.get('id')}:{alternative_index}"
                )
                primary_validation_id = f"{pair_id}:primary"
                auxiliary_validation_id = f"{pair_id}:auxiliary"
                primary_latex = str(block.get("latex") or "")
                auxiliary_latex = str(alternative["value"])
                validation_inputs.extend(
                    [
                        {"id": primary_validation_id, "latex": primary_latex},
                        {
                            "id": auxiliary_validation_id,
                            "latex": auxiliary_latex,
                        },
                    ]
                )
                pairs.append(
                    {
                        "pair_id": pair_id,
                        "document_id": document_id,
                        "source_file": document["source"]["file_name"],
                        "primary_block_id": block.get("id"),
                        "auxiliary_block_id": alternative.get("block_id"),
                        "agreement": alternative.get("agreement"),
                        "match_score": alternative.get("match_score"),
                        "value_similarity": alternative.get("value_similarity"),
                        "primary_latex": primary_latex,
                        "auxiliary_latex": auxiliary_latex,
                        "primary_validation_id": primary_validation_id,
                        "auxiliary_validation_id": auxiliary_validation_id,
                    }
                )

    katex_version, validation = _katex_validate(
        validation_inputs,
        node_executable=node_executable,
    )
    for pair in pairs:
        primary = validation[pair.pop("primary_validation_id")]
        auxiliary = validation[pair.pop("auxiliary_validation_id")]
        pair["primary_renderable"] = bool(primary["valid"])
        pair["primary_render_error"] = primary["error"]
        pair["auxiliary_renderable"] = bool(auxiliary["valid"])
        pair["auxiliary_render_error"] = auxiliary["error"]
        pair["renderability_decision"] = (
            "select-auxiliary"
            if not primary["valid"] and auxiliary["valid"]
            else "retain-primary"
        )

    selectable = [
        pair
        for pair in pairs
        if pair["renderability_decision"] == "select-auxiliary"
    ]
    return {
        "schema_version": "1.0",
        "policy": {
            "gold_used": False,
            "decision": (
                "select auxiliary formula only when primary fails strict local "
                "KaTeX rendering and the spatially aligned auxiliary succeeds"
            ),
            "katex_strict": "error",
            "katex_trust": False,
        },
        "documents_root": str(documents_root.resolve()),
        "katex_version": katex_version,
        "formula_pair_count": len(pairs),
        "primary_invalid_auxiliary_valid_count": len(selectable),
        "selected_pair_ids": [pair["pair_id"] for pair in selectable],
        "pairs": pairs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit aligned formula candidates with pinned local KaTeX."
    )
    parser.add_argument("documents_root", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--node-executable", default="node")
    args = parser.parse_args()

    report = analyze(
        args.documents_root.resolve(),
        node_executable=args.node_executable,
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "formula_pair_count": report["formula_pair_count"],
                "primary_invalid_auxiliary_valid_count": report[
                    "primary_invalid_auxiliary_valid_count"
                ],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
