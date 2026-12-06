from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import document_markdown
from pipeline.normalize.formula_syntax import repair_formula_syntax
from pipeline.protocol import validate_document


KATEX_VALIDATOR = PROJECT_ROOT / "scripts" / "katex_validate.js"
DISPLAY_FORMULA = re.compile(r"\$\$(.*?)\$\$|\\\[(.*?)\\\]", re.DOTALL)
ENVIRONMENT_TOKEN = re.compile(r"\\(begin|end)\{([A-Za-z*]+)\}")
INLINE_DOLLAR_FORMULA = re.compile(r"(?<!\$)\$([^$\n]+)\$(?!\$)")


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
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


def _repair_candidate(latex: str) -> tuple[str, list[str]]:
    repaired = latex
    transforms: list[str] = []
    leading = re.match(r"^(\s*)&(\s*)", repaired)
    if leading is not None:
        repaired = (
            repaired[: leading.start()]
            + leading.group(1)
            + leading.group(2)
            + repaired[leading.end() :]
        )
        transforms.append("remove-leading-alignment-marker-outside-environment")
    repaired, separator_count = re.subn(
        r"(\\end\{aligned\})\s*&\s*(\\left)",
        r"\1 \\qquad \2",
        repaired,
    )
    if separator_count:
        transforms.append("replace-outer-alignment-marker-with-spacing")

    trailing_end = re.search(
        r"(?:\\\\\s*)?\\end\{([A-Za-z*]+)\}\s*$", repaired
    )
    if trailing_end is not None:
        environment = trailing_end.group(1)
        begin_count = len(
            re.findall(rf"\\begin\{{{re.escape(environment)}\}}", repaired)
        )
        end_count = len(
            re.findall(rf"\\end\{{{re.escape(environment)}\}}", repaired)
        )
        prefix_stack: list[str] = []
        prefix_mismatch = False
        for token in ENVIRONMENT_TOKEN.finditer(
            repaired[: trailing_end.start()]
        ):
            operation, prefix_environment = token.groups()
            if operation == "begin":
                prefix_stack.append(prefix_environment)
            elif prefix_stack and prefix_stack[-1] == prefix_environment:
                prefix_stack.pop()
            else:
                prefix_mismatch = True
                break
        if (
            end_count > begin_count
            and not prefix_mismatch
            and not prefix_stack
        ):
            repaired = repaired[: trailing_end.start()].rstrip()
            transforms.append("remove-orphan-trailing-environment-close")

    stack: list[str] = []
    mismatched = False
    for token in ENVIRONMENT_TOKEN.finditer(repaired):
        operation, environment = token.groups()
        if operation == "begin":
            stack.append(environment)
        elif stack and stack[-1] == environment:
            stack.pop()
        else:
            mismatched = True
            break
    if not mismatched and len(stack) == 1:
        environment = stack[0]
        repaired = repaired.rstrip() + rf"\end{{{environment}}}"
        transforms.append("close-single-trailing-environment")
    return repaired, transforms


def _mixed_inline_delimiter_candidates(
    markdown: str,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(markdown):
        start = markdown.find("$", cursor)
        if start < 0:
            break
        if markdown.startswith("$$", start):
            display_end = markdown.find("$$", start + 2)
            cursor = len(markdown) if display_end < 0 else display_end + 2
            continue
        dollar_end = markdown.find("$", start + 1)
        mixed_end = markdown.find(r"\)", start + 1)
        newline = markdown.find("\n", start + 1)
        if (
            mixed_end >= 0
            and (dollar_end < 0 or mixed_end < dollar_end)
            and (newline < 0 or mixed_end < newline)
        ):
            latex = markdown[start + 1 : mixed_end]
            if latex.strip():
                original = markdown[start : mixed_end + 2]
                candidates.append(
                    {
                        "start": start,
                        "end": mixed_end + 2,
                        "original": original,
                        "replacement": rf"\({latex}\)",
                        "latex": latex,
                        "transform": "normalize-dollar-open-backslash-paren-close",
                    }
                )
            cursor = mixed_end + 2
            continue
        if dollar_end >= 0:
            latex = markdown[start + 1 : dollar_end]
            repaired, transforms = repair_formula_syntax(latex)
            if repaired != latex and transforms:
                punctuation = repaired[-1:] if repaired[-1:] in "?!.,;:" else ""
                math_payload = repaired[:-1].rstrip() if punctuation else repaired
                replacement = f"${math_payload}${punctuation}"
                candidates.append(
                    {
                        "start": start,
                        "end": dollar_end + 1,
                        "original": markdown[start : dollar_end + 1],
                        "replacement": replacement,
                        "latex": math_payload,
                        "transform": "+".join(transforms),
                    }
                )
            cursor = dollar_end + 1
            continue
        break
    return candidates


def _paired_inline_parenthesis_candidates(
    markdown: str,
) -> list[dict[str, Any]]:
    """Move a visibly paired parenthesis across an inline-math boundary.

    This changes delimiter placement only. Every non-delimiter character keeps
    the same order, so the rule cannot invent or delete recognized content.
    """
    candidates: list[dict[str, Any]] = []
    for match in INLINE_DOLLAR_FORMULA.finditer(markdown):
        payload = match.group(1)
        leading_size = len(payload) - len(payload.lstrip())
        stripped = payload.lstrip()
        if not stripped.startswith("("):
            continue
        if stripped.count("(") - stripped.count(")") != 1:
            continue
        suffix_start = match.end()
        suffix = markdown[suffix_start:]
        close_offset = suffix.find(")")
        if close_offset < 0:
            continue
        prefix_before_close = suffix[:close_offset]
        if "$" in prefix_before_close or "\n" in prefix_before_close:
            continue
        if any(mark in prefix_before_close for mark in ".!?;:"):
            continue
        latex = stripped[1:].strip()
        if not latex:
            continue
        end = suffix_start + close_offset + 1
        leading = payload[:leading_size]
        replacement = (
            leading
            + "("
            + "$"
            + stripped[1:]
            + "$"
            + suffix[: close_offset + 1]
        )
        original = markdown[match.start():end]
        if original.replace("$", "") != replacement.replace("$", ""):
            continue
        candidates.append(
            {
                "start": match.start(),
                "end": end,
                "original": original,
                "replacement": replacement,
                "latex": latex,
                "transform": "move-matched-parenthesis-outside-inline-math",
            }
        )
    return candidates


def _validate(
    values: list[dict[str, str]], node_executable: str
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


def run(
    dataset_root: Path,
    fusion_root: Path,
    output_root: Path,
    *,
    node_executable: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")
    outputs_root = output_root / "outputs"
    documents_root = output_root / "documents"
    outputs_root.mkdir(parents=True)
    documents_root.mkdir(parents=True)

    source_experiment = _read_json(fusion_root / "experiment.json")
    infinity_experiment_path = Path(
        str(source_experiment["inputs"]["infinity_experiment"])
    ).resolve()
    infinity_experiment = _read_json(infinity_experiment_path)
    prepared: list[dict[str, Any]] = []
    validation_inputs: list[dict[str, str]] = []
    for source_record in source_experiment.get("records", []):
        if (
            not isinstance(source_record, dict)
            or source_record.get("status") != "COMPLETED"
        ):
            continue
        document_id = str(source_record["id"])
        document_path = (
            fusion_root / "documents" / document_id / "document.json"
        )
        document = copy.deepcopy(_read_json(document_path))
        validate_document(document)
        rendering = document.get("rendering")
        if not isinstance(rendering, dict) or not isinstance(
            rendering.get("primary_markdown"), str
        ):
            raise ValueError(f"Lossless Markdown missing: {document_id}")
        markdown = str(rendering["primary_markdown"])
        fragments: list[dict[str, Any]] = []
        for index, match in enumerate(DISPLAY_FORMULA.finditer(markdown)):
            latex = (
                match.group(1)
                if match.group(1) is not None
                else match.group(2) or ""
            )
            repaired, transforms = _repair_candidate(latex)
            if not transforms or repaired == latex:
                continue
            base_id = f"{document_id}:{index}"
            validation_inputs.extend(
                [
                    {"id": f"{base_id}:original", "latex": latex},
                    {"id": f"{base_id}:repaired", "latex": repaired},
                ]
            )
            fragments.append(
                {
                    "id": base_id,
                    "start": match.start(),
                    "end": match.end(),
                    "delimiter": "$$" if match.group(1) is not None else r"\[",
                    "original_latex": latex,
                    "repaired_latex": repaired,
                    "transforms": transforms,
                }
            )
        prepared.append(
            {
                "source_record": source_record,
                "document": document,
                "document_path": document_path,
                "markdown": markdown,
                "fragments": fragments,
            }
        )

    katex_version, validation = _validate(
        validation_inputs, node_executable
    )
    records: list[dict[str, Any]] = []
    for item in prepared:
        source_record = item["source_record"]
        document = item["document"]
        document_id = str(source_record["id"])
        source = Path(str(source_record["source"])).resolve()
        markdown = str(item["markdown"])
        selected: list[dict[str, Any]] = []
        for fragment in reversed(item["fragments"]):
            original = validation[f"{fragment['id']}:original"]
            repaired = validation[f"{fragment['id']}:repaired"]
            if original["valid"] or not repaired["valid"]:
                continue
            delimiter = str(fragment["delimiter"])
            replacement = (
                f"$${fragment['repaired_latex']}$$"
                if delimiter == "$$"
                else f"\\[{fragment['repaired_latex']}\\]"
            )
            markdown = (
                markdown[: int(fragment["start"])]
                + replacement
                + markdown[int(fragment["end"]) :]
            )
            selected.append(
                {
                    "fragment_id": fragment["id"],
                    "original_latex": fragment["original_latex"],
                    "repaired_latex": fragment["repaired_latex"],
                    "transforms": fragment["transforms"],
                    "original_render_error": original["error"],
                    "repaired_renderable": True,
                    "gold_used": False,
                }
            )
        selected.reverse()

        rendering = document["rendering"]
        rendering.update(
            {
                "primary_markdown": markdown,
                "primary_markdown_sha256": _sha256_text(markdown),
                "formula_syntax_repair_applied": bool(selected),
            }
        )
        document["run_id"] = f"formula-syntax-repair-{document_id}"
        document["created_at"] = datetime.now(UTC).isoformat()
        document["recognition"]["mode"] = (
            "infinity-primary-conservative-katex-syntax-repair"
        )
        document["formula_syntax_repair"] = {
            "gold_used": False,
            "katex_version": katex_version,
            "selection_rule": (
                "apply only when the original display fragment fails strict "
                "pinned KaTeX, the repair succeeds, and no recognized "
                "alphanumeric or command token is replaced"
            ),
            "repair_count": len(selected),
            "repairs": selected,
        }
        validate_document(document)

        relative_pdf = source.relative_to(dataset_root)
        output_path = outputs_root / relative_pdf.with_suffix(".md")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            document_markdown(document, item["document_path"].parent),
            encoding="utf-8",
            newline="\n",
        )
        destination_document = (
            documents_root / document_id / "document.json"
        )
        _write_json(destination_document, document)
        records.append(
            {
                "id": document_id,
                "category": source_record.get("category"),
                "source": str(source),
                "status": "COMPLETED",
                "output": str(output_path),
                "document": str(destination_document),
                "repair_count": len(selected),
                "repairs": selected,
            }
        )

    postprocess_elapsed_seconds = time.perf_counter() - started
    inference_elapsed_seconds = float(
        infinity_experiment.get("elapsed_seconds") or 0.0
    )
    result = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "framework": "falconest-fusion",
        "version": "1.1-experimental",
        "mode": "infinity-primary-conservative-katex-syntax-repair",
        "policy": {
            "gold_used_for_decisions": False,
            "katex_version": katex_version,
            "recognized_tokens_replaced": False,
            "rule": (
                "remove or convert only illegal alignment markers outside "
                "alignment environments, gated by invalid-to-valid KaTeX"
            ),
        },
        "inputs": {
            "fusion_experiment": str((fusion_root / "experiment.json").resolve()),
            "infinity_experiment": str(infinity_experiment_path),
        },
        "required_inference_profiles": ["infinity-parser2-flash"],
        "auxiliary_inference_required_for_repair": False,
        "expected_documents": len(records),
        "completed_documents": len(records),
        "failed_documents": 0,
        "inference_elapsed_seconds": inference_elapsed_seconds,
        "postprocess_elapsed_seconds": round(
            postprocess_elapsed_seconds, 6
        ),
        "elapsed_seconds": round(
            inference_elapsed_seconds + postprocess_elapsed_seconds, 6
        ),
        "repaired_formula_fragment_count": sum(
            int(record["repair_count"]) for record in records
        ),
        "records": records,
    }
    _write_json(output_root / "experiment.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Apply Gold-free conservative LaTeX syntax repairs to lossless "
            "primary Markdown."
        )
    )
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("fusion_root", type=Path)
    parser.add_argument("output_root", type=Path)
    parser.add_argument("--node-executable", default="node")
    args = parser.parse_args()

    result = run(
        args.dataset_root.resolve(),
        args.fusion_root.resolve(),
        args.output_root.resolve(),
        node_executable=args.node_executable,
    )
    print(
        json.dumps(
            {
                "completed_documents": result["completed_documents"],
                "repaired_formula_fragment_count": result[
                    "repaired_formula_fragment_count"
                ],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
