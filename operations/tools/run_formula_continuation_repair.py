from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


DISPLAY_MATH_RE = re.compile(
    r"\$\$(?P<dollar>.*?)\$\$|\\\[(?P<bracket>.*?)\\\]",
    re.DOTALL,
)
UNDERLINE_RE = re.compile(
    r"\\underline\{(?P<body>(?:[^{}]|\{[^{}]*\})*)\}",
    re.DOTALL,
)
CONTINUATION_RE = re.compile(r"\\?&\s*c\b\.?", re.IGNORECASE)
DOTS_RE = re.compile(r"\\dots\b")
ENVIRONMENT_RE = re.compile(
    r"\\(?:begin|end)\s*\{[^{}]+\}(?:\s*\{[^{}]+\})?",
    re.IGNORECASE,
)
COMMAND_RE = re.compile(r"\\[A-Za-z]+")


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def alphanumeric_signature(formula: str) -> str:
    value = CONTINUATION_RE.sub("", formula)
    value = DOTS_RE.sub("", value)
    value = ENVIRONMENT_RE.sub("", value)
    value = COMMAND_RE.sub("", value)
    return re.sub(r"[^0-9A-Za-z]+", "", value).lower()


def accepted_candidate_signatures(
    crop_experiments: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    by_signature: dict[str, list[dict[str, Any]]] = {}
    decisions: list[dict[str, Any]] = []
    for experiment in crop_experiments:
        for record in experiment.get("records", []):
            if not isinstance(record, dict) or record.get("status") != "COMPLETED":
                continue
            primary = str(record.get("primary_candidate") or "")
            glm_candidate = str(record.get("glm_ocr_candidate") or "")
            primary_dots = len(DOTS_RE.findall(primary))
            glm_continuations = len(CONTINUATION_RE.findall(glm_candidate))
            glm_continuation_match = CONTINUATION_RE.search(glm_candidate)
            primary_signature = alphanumeric_signature(primary)
            glm_signature = alphanumeric_signature(glm_candidate)
            accepted = (
                primary_dots == 1
                and glm_continuations == 1
                and bool(primary_signature)
                and primary_signature == glm_signature
            )
            decision = {
                "block_id": record.get("block_id"),
                "primary_candidate": primary,
                "glm_ocr_candidate": glm_candidate,
                "primary_dots": primary_dots,
                "glm_continuations": glm_continuations,
                "replacement_symbol": (
                    r"\&c."
                    if glm_continuation_match is not None
                    and glm_continuation_match.group(0).rstrip().endswith(".")
                    else r"\&c"
                ),
                "primary_signature": primary_signature,
                "glm_signature": glm_signature,
                "accepted": accepted,
                "reason": (
                    "single-dots-single-continuation-alphanumeric-agreement"
                    if accepted
                    else "conservative-cross-model-gate-rejected"
                ),
            }
            decisions.append(decision)
            if accepted:
                by_signature.setdefault(primary_signature, []).append(decision)

    unique: dict[str, dict[str, Any]] = {}
    for signature, matches in by_signature.items():
        if len(matches) == 1:
            unique[signature] = matches[0]
        else:
            for match in matches:
                match["accepted"] = False
                match["reason"] = "ambiguous-duplicate-signature"
    return unique, decisions


def repair_markdown(
    markdown: str,
    candidates: dict[str, dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    operations: list[dict[str, Any]] = []

    def repair_fragment(fragment: str) -> str:
        if len(DOTS_RE.findall(fragment)) != 1:
            return fragment
        signature = alphanumeric_signature(fragment)
        evidence = candidates.get(signature)
        if evidence is None:
            return fragment
        replacement_symbol = str(evidence.get("replacement_symbol") or r"\&c")
        repaired = DOTS_RE.sub(
            lambda _: replacement_symbol,
            fragment,
            count=1,
        )
        operations.append(
            {
                "operation": "restore-antique-continuation-mark",
                "block_id": evidence.get("block_id"),
                "alphanumeric_signature": signature,
                "recognized_alphanumeric_changed": False,
                "source_symbol": r"\dots",
                "replacement_symbol": replacement_symbol,
                "evidence": (
                    "GLM-OCR crop candidate contains one continuation mark "
                    "and agrees on every alphanumeric token"
                ),
            }
        )
        return repaired

    def replace_display(match: re.Match[str]) -> str:
        fragment = match.group("dollar")
        delimiter = "$$"
        if fragment is None:
            fragment = match.group("bracket")
            delimiter = r"\["
        if fragment is None:
            return match.group(0)
        repaired = repair_fragment(fragment)
        if delimiter == "$$":
            return f"$${repaired}$$"
        return rf"\[{repaired}\]"

    repaired_markdown = DISPLAY_MATH_RE.sub(replace_display, markdown)

    def replace_underline(match: re.Match[str]) -> str:
        body = match.group("body")
        repaired = repair_fragment(rf"\underline{{{body}}}")
        return repaired

    repaired_markdown = UNDERLINE_RE.sub(replace_underline, repaired_markdown)
    return repaired_markdown, operations


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Conservatively restore antique formula continuation marks using "
            "Gold-free cross-model crop agreement."
        )
    )
    parser.add_argument("source_experiment", type=Path)
    parser.add_argument("output_root", type=Path)
    parser.add_argument(
        "--crop-experiment",
        type=Path,
        action="append",
        required=True,
    )
    args = parser.parse_args()

    output_root = args.output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")

    source_experiment = _read_json(args.source_experiment.resolve())
    crop_experiments = [
        _read_json(path.resolve()) for path in args.crop_experiment
    ]
    candidates, decisions = accepted_candidate_signatures(crop_experiments)
    outputs_root = output_root / "outputs"
    records: list[dict[str, Any]] = []
    operation_count = 0
    for source_record in source_experiment.get("records", []):
        if not isinstance(source_record, dict):
            continue
        source_output = Path(str(source_record["output"])).resolve()
        source_markdown = source_output.read_text(
            encoding="utf-8",
            errors="strict",
        )
        repaired, operations = repair_markdown(source_markdown, candidates)
        source_path = Path(str(source_record["source"])).resolve()
        relative_pdf = Path(str(source_path).replace("\\", "/")).parts[-3:]
        relative_path = Path(*relative_pdf).with_suffix(".md")
        output = outputs_root / relative_path
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(repaired, encoding="utf-8", newline="\n")
        operation_count += len(operations)
        records.append(
            {
                "id": source_record["id"],
                "category": source_record["category"],
                "source": str(source_path),
                "status": "COMPLETED",
                "output": str(output),
                "source_output": str(source_output),
                "source_markdown_sha256": _sha256_text(source_markdown),
                "output_markdown_sha256": _sha256_text(repaired),
                "repair_count": len(operations),
                "repairs": operations,
            }
        )

    result = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "framework": "falconest-fusion",
        "version": "1.3-experimental",
        "mode": (
            "infinity-primary-conservative-katex-table-structure-and-"
            "cross-model-continuation-repair"
        ),
        "policy": {
            "gold_used_for_decisions": False,
            "holdout_used": False,
            "recognized_alphanumeric_changed": False,
            "rules": [
                "current display formula contains exactly one \\\\dots",
                "GLM-OCR crop candidate contains exactly one antique &c continuation mark",
                "after removing LaTeX structure commands and the two continuation tokens, every alphanumeric token must agree",
                "candidate signature must be unique; only \\\\dots is changed to \\\\&c",
            ],
        },
        "inputs": {
            "source_experiment": str(args.source_experiment.resolve()),
            "crop_experiments": [
                str(path.resolve()) for path in args.crop_experiment
            ],
        },
        "required_inference_profiles": [
            "infinity-parser2-flash",
            "glm-ocr-layout-guided-formula-crops",
        ],
        "expected_documents": len(records),
        "completed_documents": len(records),
        "failed_documents": 0,
        "candidate_decisions": decisions,
        "accepted_candidate_count": sum(
            decision["accepted"] for decision in decisions
        ),
        "repaired_formula_operation_count": operation_count,
        "records": records,
        "created_at": datetime.now(UTC).isoformat(),
    }
    _write_json(output_root / "experiment.json", result)
    print(
        json.dumps(
            {
                "completed_documents": len(records),
                "accepted_candidates": result["accepted_candidate_count"],
                "repair_operations": operation_count,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
