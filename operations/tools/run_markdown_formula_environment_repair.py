from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from operations.tools.run_formula_syntax_repair import (
    DISPLAY_FORMULA,
    _repair_candidate,
    _validate,
)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def run(
    source_outputs: Path,
    output_root: Path,
    *,
    node_executable: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    source_outputs = source_outputs.resolve()
    output_root = output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")
    outputs_root = output_root / "outputs"
    shutil.copytree(source_outputs, outputs_root)

    prepared: list[dict[str, Any]] = []
    validation_inputs: list[dict[str, str]] = []
    for output in sorted(outputs_root.rglob("*.md")):
        markdown = output.read_text(encoding="utf-8", errors="strict")
        fragments: list[dict[str, Any]] = []
        relative = output.relative_to(outputs_root).as_posix()
        for index, match in enumerate(DISPLAY_FORMULA.finditer(markdown)):
            latex = match.group(1) if match.group(1) is not None else match.group(2) or ""
            repaired, transforms = _repair_candidate(latex)
            if not transforms or repaired == latex:
                continue
            fragment_id = f"{relative}:{index}"
            validation_inputs.extend(
                [
                    {"id": f"{fragment_id}:original", "latex": latex},
                    {"id": f"{fragment_id}:repaired", "latex": repaired},
                ]
            )
            fragments.append(
                {
                    "id": fragment_id,
                    "start": match.start(),
                    "end": match.end(),
                    "delimiter": "$$" if match.group(1) is not None else r"\[",
                    "original_latex": latex,
                    "repaired_latex": repaired,
                    "transforms": transforms,
                }
            )
        prepared.append(
            {"output": output, "relative": relative, "markdown": markdown, "fragments": fragments}
        )

    katex_version, validation = _validate(validation_inputs, node_executable)
    records: list[dict[str, Any]] = []
    selected_total = 0
    rejected_total = 0
    for item in prepared:
        markdown = str(item["markdown"])
        selected: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for fragment in reversed(item["fragments"]):
            original = validation[f"{fragment['id']}:original"]
            repaired = validation[f"{fragment['id']}:repaired"]
            audit = {
                "fragment_id": fragment["id"],
                "original_latex": fragment["original_latex"],
                "repaired_latex": fragment["repaired_latex"],
                "transforms": fragment["transforms"],
                "original_renderable": bool(original["valid"]),
                "original_render_error": original.get("error"),
                "repaired_renderable": bool(repaired["valid"]),
                "gold_used": False,
            }
            if original["valid"] or not repaired["valid"]:
                rejected.append(audit)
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
            selected.append(audit)
        selected.reverse()
        rejected.reverse()
        item["output"].write_text(markdown, encoding="utf-8", newline="\n")
        selected_total += len(selected)
        rejected_total += len(rejected)
        records.append(
            {
                "output": str(item["output"]),
                "relative_output": item["relative"],
                "selected_count": len(selected),
                "rejected_count": len(rejected),
                "selected": selected,
                "rejected": rejected,
            }
        )

    result = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "mode": "strict-katex-environment-repair",
        "source_outputs": str(source_outputs),
        "outputs_root": str(outputs_root),
        "gold_used_for_decisions": False,
        "katex_version": katex_version,
        "selection_rule": (
            "Apply only deterministic trailing environment pairing changes "
            "when the original display formula fails pinned strict KaTeX and "
            "the candidate passes it."
        ),
        "document_count": len(prepared),
        "selected_count": selected_total,
        "rejected_count": rejected_total,
        "postprocess_elapsed_seconds": round(time.perf_counter() - started, 6),
        "records": records,
    }
    _write_json(output_root / "experiment.json", result)
    return result


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("source_outputs", type=Path)
    parser.add_argument("output_root", type=Path)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    result = run(args.source_outputs, args.output_root, node_executable=args.node)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
