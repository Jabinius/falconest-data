from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from collections import defaultdict
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_text(value: str, *, caseless: bool = False) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = "".join(character for character in value if not character.isspace())
    return value.casefold() if caseless else value


def _block_text(block: dict[str, Any]) -> str:
    if block.get("type") == "formula":
        return str(block.get("latex") or "")
    if block.get("type") == "table":
        return str(block.get("table", {}).get("markdown") or "")
    return str(block.get("text") or block.get("markdown") or "")


def _page_outputs(document: dict[str, Any]) -> dict[int, str]:
    grouped: dict[int, list[str]] = defaultdict(list)
    for block in document.get("blocks", []):
        if not isinstance(block, dict) or not isinstance(block.get("page"), int):
            continue
        if block.get("semantic_role") == "source_page_facsimile":
            continue
        text = _block_text(block).strip()
        if text:
            grouped[int(block["page"])].append(text)
    return {page: "\n".join(values) for page, values in grouped.items()}


def _longest_contiguous_ratio(gold: str, output: str) -> float:
    if not gold:
        return 1.0
    if not output:
        return 0.0
    match = SequenceMatcher(None, gold, output, autojunk=False).find_longest_match()
    return match.size / len(gold)


def _run_seconds(run: dict[str, Any]) -> float | None:
    try:
        started = datetime.fromisoformat(str(run["started_at"]))
        finished = datetime.fromisoformat(str(run["finished_at"]))
        return (finished - started).total_seconds()
    except (KeyError, TypeError, ValueError):
        return None


def evaluate_run(
    run_dir: Path,
    gold_pages: list[dict[str, Any]],
) -> dict[str, Any]:
    run = _read(run_dir / "run.json")
    document = _read(run_dir / "document.json")
    validation = _read(run_dir / "validation" / "report.json")
    outputs = _page_outputs(document)
    totals: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "spans": 0,
            "strict": 0,
            "caseless": 0,
            "fuzzy_90": 0,
            "characters": 0,
            "strict_characters": 0,
            "fuzzy_90_characters": 0,
        }
    )
    labels: dict[str, dict[str, int]] = defaultdict(
        lambda: {"spans": 0, "strict": 0, "fuzzy_90": 0}
    )
    page_results = []
    link_pairs_total = 0
    link_pairs_with_both_endpoints = 0
    for page_record in gold_pages:
        page = int(page_record["page"])
        language = str(page_record["language"])
        output = outputs.get(page, "")
        strict_output = normalize_text(output)
        caseless_output = normalize_text(output, caseless=True)
        annotations = [
            item
            for item in page_record.get("annotations", [])
            if isinstance(item, dict) and normalize_text(str(item.get("text") or ""))
        ]
        id_to_result: dict[int, bool] = {}
        page_counts = {"spans": 0, "strict": 0, "fuzzy_90": 0}
        for annotation in annotations:
            text = str(annotation.get("text") or "")
            gold = normalize_text(text)
            gold_caseless = normalize_text(text, caseless=True)
            strict = gold in strict_output
            caseless = gold_caseless in caseless_output
            ratio = 1.0 if strict else _longest_contiguous_ratio(gold, strict_output)
            fuzzy = ratio >= 0.9
            label = str(annotation.get("label") or "other")
            for key in (language, "__all__"):
                totals[key]["spans"] += 1
                totals[key]["strict"] += int(strict)
                totals[key]["caseless"] += int(caseless)
                totals[key]["fuzzy_90"] += int(fuzzy)
                totals[key]["characters"] += len(gold)
                totals[key]["strict_characters"] += len(gold) if strict else 0
                totals[key]["fuzzy_90_characters"] += len(gold) if fuzzy else 0
            labels[label]["spans"] += 1
            labels[label]["strict"] += int(strict)
            labels[label]["fuzzy_90"] += int(fuzzy)
            page_counts["spans"] += 1
            page_counts["strict"] += int(strict)
            page_counts["fuzzy_90"] += int(fuzzy)
            if isinstance(annotation.get("id"), int):
                id_to_result[int(annotation["id"])] = fuzzy
        pairs: set[tuple[int, int]] = set()
        for annotation in annotations:
            for pair in annotation.get("linking", []):
                if isinstance(pair, list) and len(pair) == 2:
                    left, right = sorted((int(pair[0]), int(pair[1])))
                    pairs.add((left, right))
        link_pairs_total += len(pairs)
        link_pairs_with_both_endpoints += sum(
            bool(id_to_result.get(left)) and bool(id_to_result.get(right))
            for left, right in pairs
        )
        page_results.append(
            {
                "page": page,
                "language": language,
                "output_nonempty": bool(strict_output),
                **page_counts,
            }
        )

    def rates(value: dict[str, int]) -> dict[str, Any]:
        spans = value["spans"]
        characters = value["characters"]
        return {
            **value,
            "strict_span_recall": value["strict"] / spans if spans else None,
            "caseless_span_recall": value["caseless"] / spans if spans else None,
            "fuzzy_90_span_recall": value["fuzzy_90"] / spans if spans else None,
            "strict_character_weighted_recall": (
                value["strict_characters"] / characters if characters else None
            ),
            "fuzzy_90_character_weighted_recall": (
                value["fuzzy_90_characters"] / characters if characters else None
            ),
        }

    label_summary = {
        label: {
            **value,
            "strict_span_recall": value["strict"] / value["spans"],
            "fuzzy_90_span_recall": value["fuzzy_90"] / value["spans"],
        }
        for label, value in sorted(labels.items())
    }
    html = (run_dir / "document.html").read_text(encoding="utf-8", errors="strict")
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    return {
        "run_id": run.get("run_id"),
        "framework": run.get("framework"),
        "version": run.get("version"),
        "mode": run.get("mode"),
        "status": run.get("status"),
        "adapter_seconds": run.get("elapsed_seconds"),
        "end_to_end_seconds": _run_seconds(run),
        "pages": document.get("source", {}).get("page_count"),
        "represented_pages": len(outputs),
        "blocks": len(blocks),
        "replacement_characters": html.count("\ufffd"),
        "validation": validation.get("summary", {}),
        "languages": {
            key: rates(value) for key, value in totals.items() if key != "__all__"
        },
        "overall": rates(totals["__all__"]),
        "labels": label_summary,
        "linking": {
            "official_link_pairs": link_pairs_total,
            "pairs_with_both_endpoint_texts_fuzzy_90": link_pairs_with_both_endpoints,
            "endpoint_coverage": (
                link_pairs_with_both_endpoints / link_pairs_total
                if link_pairs_total
                else None
            ),
            "structured_link_recall": None,
            "status": "UNMEASURED_OUTPUT_PROTOCOL_HAS_NO_XFUND_KIE_LINKS",
        },
        "page_results": page_results,
        "claim_boundary": (
            "Strict and fuzzy span recall score only official XFUND annotated text. "
            "Fuzzy_90 means at least 90% of the normalized Gold span occurs contiguously; "
            "it is reported separately and never replaces strict recall. Endpoint coverage "
            "does not prove key-value relation recovery. Unannotated page content, reading "
            "order, styles, tables, native form controls and image semantics remain unscored."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--runs-root", required=True, type=Path)
    parser.add_argument("--run-id", action="append", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    case = args.case.resolve()
    runs_root = args.runs_root.resolve()
    output = args.output.resolve()
    manifest = _read(case / "manifest.json")
    results = [
        evaluate_run(runs_root / run_id, manifest["pages"])
        for run_id in args.run_id
    ]
    report = {
        "schema_version": "xfund-multilingual-forms-method-matrix-v1",
        "status": "COMPLETED_DEVELOPMENT_TEXT_SCOPE_ONLY",
        "created_at": datetime.now(UTC).isoformat(),
        "case": str(case),
        "case_manifest_sha256": _sha(case / "manifest.json"),
        "source_pdf_sha256": manifest["source_pdf_sha256"],
        "pages": manifest["selection"]["pages"],
        "languages": manifest["selection"]["languages"],
        "gold_scope": manifest["development_gold_scope"],
        "not_gold": manifest["not_gold"],
        "results": results,
        "ranking": [
            item["run_id"]
            for item in sorted(
                results,
                key=lambda value: (
                    float(value["overall"]["strict_span_recall"] or 0),
                    -float(value["end_to_end_seconds"] or 0),
                ),
                reverse=True,
            )
        ],
        "holdout": False,
        "full_richtext_score_eligible": False,
        "claim_boundary": (
            "This development matrix compares official annotated-text coverage on twenty "
            "raster-wrapped multilingual forms. It does not rank full rich-text fidelity, "
            "does not open the frozen holdout, and retains process and validation failures."
        ),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "ranking": report["ranking"],
                "results": [
                    {
                        "run_id": item["run_id"],
                        "strict": item["overall"]["strict_span_recall"],
                        "fuzzy_90": item["overall"]["fuzzy_90_span_recall"],
                        "seconds": item["end_to_end_seconds"],
                        "replacement": item["replacement_characters"],
                    }
                    for item in results
                ],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
