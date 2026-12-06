from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.compile_region_gold_reviews import load_review, normalize


ROOT = Path(__file__).resolve().parents[2]


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _review_rows(
    path: Path,
    candidate: dict[str, Any],
    candidate_hash: str,
) -> tuple[str, dict[str, dict[str, Any]]]:
    review = load_review(path)
    reviewer = str(review["reviewer"]).strip()
    if review.get("candidate_sha256") != candidate_hash:
        raise ValueError(f"{path}: candidate manifest hash mismatch")
    if review.get("source_annotation_sha256") != candidate.get(
        "source_annotation_sha256"
    ):
        raise ValueError(f"{path}: source annotation hash mismatch")
    expected = [(str(item["id"]), str(item["axis"])) for item in candidate["items"]]
    actual = [(str(item.get("id") or ""), str(item.get("axis") or "")) for item in review["items"]]
    if actual != expected:
        raise ValueError(f"{path}: item order or coverage mismatch")
    rows: dict[str, dict[str, Any]] = {}
    for item in review["items"]:
        item_id = str(item["id"])
        axis = str(item["axis"])
        decision = str(item.get("decision") or "")
        if decision not in {"VERIFIED", "UNCERTAIN"}:
            raise ValueError(f"{path}: invalid decision for {item_id}")
        transcription = str(item.get("transcription") or "").strip()
        normalized = normalize(axis, transcription) if decision == "VERIFIED" else None
        rows[item_id] = {
            "decision": decision,
            "transcription": transcription,
            "normalized": normalized,
            "notes": str(item.get("notes") or ""),
        }
    return reviewer, rows


def compare(
    candidate_path: Path,
    review_a_path: Path,
    review_b_path: Path,
    output_root: Path,
) -> dict[str, Any]:
    candidate_path = candidate_path.resolve()
    review_a_path = review_a_path.resolve()
    review_b_path = review_b_path.resolve()
    output_root = output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite review comparison: {output_root}")
    candidate = _read(candidate_path)
    candidate_hash = _sha(candidate_path)
    reviewer_a, rows_a = _review_rows(review_a_path, candidate, candidate_hash)
    reviewer_b, rows_b = _review_rows(review_b_path, candidate, candidate_hash)
    if reviewer_a.casefold() == reviewer_b.casefold():
        raise ValueError("The two independent reviewers must be distinct")

    agreed: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for source in candidate["items"]:
        item_id = str(source["id"])
        axis = str(source["axis"])
        left = rows_a[item_id]
        right = rows_b[item_id]
        exact = (
            left["decision"] == "VERIFIED"
            and right["decision"] == "VERIFIED"
            and left["normalized"] == right["normalized"]
        )
        identity = {
            "id": item_id,
            "axis": axis,
            "page_id": source["page_id"],
            "visual": source["visual"],
        }
        if exact:
            agreed.append(
                {
                    **identity,
                    "gold": left["normalized"],
                    "basis": "two-distinct-reviewers-canonical-agreement",
                }
            )
        else:
            pending.append(
                {
                    **identity,
                    "review_a": {"reviewer": reviewer_a, **left},
                    "review_b": {"reviewer": reviewer_b, **right},
                }
            )

    axis_summary: dict[str, dict[str, int]] = {}
    for axis in sorted({str(item["axis"]) for item in candidate["items"]}):
        axis_summary[axis] = {
            "items": sum(str(item["axis"]) == axis for item in candidate["items"]),
            "agreed": sum(str(item["axis"]) == axis for item in agreed),
            "requires_adjudication": sum(str(item["axis"]) == axis for item in pending),
        }
    output_root.mkdir(parents=True)
    report_path = output_root / "agreement-report.json"
    report = {
        "schema_version": "falconest-region-review-agreement-1.0",
        "status": "AWAITING_ADJUDICATION" if pending else "TWO_REVIEWER_AGREEMENT_COMPLETE",
        "created_at": datetime.now(UTC).isoformat(),
        "candidate_manifest": _relative(candidate_path),
        "candidate_sha256": candidate_hash,
        "source_annotation_sha256": candidate["source_annotation_sha256"],
        "reviewers": [reviewer_a, reviewer_b],
        "review_sha256": [_sha(review_a_path), _sha(review_b_path)],
        "counts": {
            "items": len(candidate["items"]),
            "canonical_agreements": len(agreed),
            "requires_adjudication": len(pending),
        },
        "axis_summary": axis_summary,
        "agreed_items": agreed,
        "pending_items": pending,
        "human_verified": not pending,
        "score_eligible": not pending,
        "holdout": False,
        "automatic_model_replacement_allowed": False,
        "claim_boundary": (
            "Only independently VERIFIED values that match after the axis-specific, "
            "lossless canonicalization are accepted. Any uncertainty or disagreement "
            "requires a distinct third reviewer. This is development Gold, not holdout."
        ),
    }
    _write(report_path, report)
    adjudication_path = output_root / "adjudication.html"
    _render_adjudication(report, report_path, adjudication_path)
    return {
        "report": str(report_path),
        "adjudication": str(adjudication_path),
        "status": report["status"],
        **report["counts"],
    }


def _data_url(path: Path) -> str:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _render_adjudication(
    report: dict[str, Any], report_path: Path, output: Path
) -> None:
    payload = json.loads(json.dumps(report, ensure_ascii=False))
    for item in payload["pending_items"]:
        item["visual_data_url"] = _data_url(ROOT / item["visual"]["path"])
    payload["agreement_report"] = _relative(report_path)
    payload["agreement_report_sha256"] = _sha(report_path)
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape("区域 Gold 分歧裁决")
    page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>body{{margin:auto;max-width:1120px;padding:24px;background:#eef3f7;color:#142033;font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}header,article{{background:white;border:1px solid #d7e0e9;border-radius:14px;padding:20px;margin:14px 0}}img{{display:block;max-width:100%;max-height:560px;margin:12px auto}}pre{{white-space:pre-wrap;word-break:break-word;background:#f4f7fa;padding:10px}}textarea,select,input{{width:100%;padding:9px;margin:5px 0 12px}}textarea{{min-height:120px;font-family:ui-monospace,Consolas,monospace}}button{{padding:10px 16px;background:#51d2c8;border:0;border-radius:8px;font-weight:700}}</style></head><body><header><h1>{title}</h1><p>仅处理两位独立审阅者不一致或至少一人不确定的项目。第三位裁决者必须依据源图独立判断；模型多数票和公开候选不能代替人工核验。</p><label>裁决者标识<input id="reviewer"></label></header><section id="items"></section><button id="export">导出裁决 JSON</button><script>
const source={encoded};const root=document.getElementById('items');const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));source.pending_items.forEach((item,index)=>root.insertAdjacentHTML('beforeend',`<article data-id="${{esc(item.id)}}" data-axis="${{esc(item.axis)}}"><h2>${{index+1}}. ${{esc(item.page_id)}} · ${{esc(item.axis)}}</h2><img src="${{item.visual_data_url}}"><h3>${{esc(item.review_a.reviewer)}}</h3><pre>${{esc(item.review_a.transcription)}}\n[${{esc(item.review_a.decision)}}] ${{esc(item.review_a.notes)}}</pre><h3>${{esc(item.review_b.reviewer)}}</h3><pre>${{esc(item.review_b.transcription)}}\n[${{esc(item.review_b.decision)}}] ${{esc(item.review_b.notes)}}</pre><label>最终结论<select class="decision"><option value="">请选择</option><option value="VERIFIED">可确定</option><option value="UNRESOLVED">源图仍无法确定</option></select></label><label>最终真值<textarea class="transcription"></textarea></label><label>裁决说明<textarea class="notes"></textarea></label></article>`));document.getElementById('export').onclick=()=>{{const reviewer=document.getElementById('reviewer').value.trim(),items=[...document.querySelectorAll('article')].map(x=>({{id:x.dataset.id,axis:x.dataset.axis,decision:x.querySelector('.decision').value,transcription:x.querySelector('.transcription').value.trim(),notes:x.querySelector('.notes').value.trim()}}));if(!reviewer||items.some(x=>!x.decision||(x.decision==='VERIFIED'&&!x.transcription))){{alert('请填写裁决者、全部结论以及可确定项的最终真值');return}}const value={{schema_version:'falconest-region-adjudication-review-1.0',reviewer,reviewed_at:new Date().toISOString(),agreement_report:source.agreement_report,agreement_report_sha256:source.agreement_report_sha256,items}};const blob=new Blob([JSON.stringify(value,null,2)+'\n'],{{type:'application/json'}}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`region-adjudication-${{reviewer.replace(/[^a-zA-Z0-9_-]+/g,'_')}}.json`;a.click();URL.revokeObjectURL(a.href)}};</script></body></html>'''
    output.write_text(page, encoding="utf-8", newline="\n")


def finalize(
    agreement_report_path: Path,
    adjudication_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    agreement_report_path = agreement_report_path.resolve()
    adjudication_path = adjudication_path.resolve()
    output_path = output_path.resolve()
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite Gold result: {output_path}")
    report = _read(agreement_report_path)
    adjudication = _read(adjudication_path)
    if report.get("schema_version") != "falconest-region-review-agreement-1.0":
        raise ValueError("Unsupported agreement report schema")
    if adjudication.get("schema_version") != "falconest-region-adjudication-review-1.0":
        raise ValueError("Unsupported adjudication schema")
    if adjudication.get("agreement_report_sha256") != _sha(agreement_report_path):
        raise ValueError("Agreement report SHA mismatch")
    reviewer = str(adjudication.get("reviewer") or "").strip()
    if not reviewer or reviewer.casefold() in {
        str(value).casefold() for value in report.get("reviewers", [])
    }:
        raise ValueError("Adjudicator must be distinct from both independent reviewers")
    expected = {str(item["id"]): str(item["axis"]) for item in report["pending_items"]}
    rows: dict[str, dict[str, Any]] = {}
    for item in adjudication.get("items", []):
        item_id = str(item.get("id") or "")
        axis = str(item.get("axis") or "")
        decision = str(item.get("decision") or "")
        transcription = str(item.get("transcription") or "").strip()
        if (
            item_id in rows
            or expected.get(item_id) != axis
            or decision not in {"VERIFIED", "UNRESOLVED"}
            or (decision == "VERIFIED" and not transcription)
        ):
            raise ValueError(f"Invalid adjudication item {item_id}")
        rows[item_id] = {
            "axis": axis,
            "decision": decision,
            "transcription": transcription,
            "notes": str(item.get("notes") or ""),
        }
    if set(rows) != set(expected):
        raise ValueError("Adjudication item set mismatch")

    items = list(report.get("agreed_items", []))
    unresolved: list[dict[str, Any]] = []
    pending_by_id = {str(item["id"]): item for item in report["pending_items"]}
    for item_id, row in rows.items():
        source = pending_by_id[item_id]
        if row["decision"] == "VERIFIED":
            items.append(
                {
                    "id": item_id,
                    "axis": row["axis"],
                    "page_id": source["page_id"],
                    "visual": source["visual"],
                    "gold": normalize(row["axis"], row["transcription"]),
                    "basis": "distinct-third-reviewer-adjudication",
                }
            )
        else:
            unresolved.append(
                {
                    "id": item_id,
                    "axis": row["axis"],
                    "page_id": source["page_id"],
                    "notes": row["notes"],
                }
            )
    items.sort(key=lambda item: str(item["id"]))
    unresolved.sort(key=lambda item: str(item["id"]))
    value = {
        "schema_version": "falconest-region-human-gold-1.0",
        "status": "VERIFIED" if not unresolved else "PARTIAL_UNRESOLVED",
        "created_at": datetime.now(UTC).isoformat(),
        "candidate_manifest": report["candidate_manifest"],
        "candidate_sha256": report["candidate_sha256"],
        "agreement_report_sha256": _sha(agreement_report_path),
        "adjudication_sha256": _sha(adjudication_path),
        "reviewers": [*report.get("reviewers", []), reviewer],
        "counts": {
            "expected": int(report["counts"]["items"]),
            "verified": len(items),
            "unresolved": len(unresolved),
        },
        "items": items,
        "unresolved_items": unresolved,
        "human_verified": not unresolved,
        "score_eligible": not unresolved,
        "holdout": False,
        "automatic_model_replacement_allowed": False,
        "claim_boundary": (
            "This Gold covers only the named development-region candidate manifest. "
            "It is not holdout evidence and does not prove universal PDF accuracy."
        ),
    }
    _write(output_path, value)
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("--candidates", required=True, type=Path)
    compare_parser.add_argument("--review-a", required=True, type=Path)
    compare_parser.add_argument("--review-b", required=True, type=Path)
    compare_parser.add_argument("--output-root", required=True, type=Path)
    final_parser = sub.add_parser("finalize")
    final_parser.add_argument("--agreement-report", required=True, type=Path)
    final_parser.add_argument("--adjudication", required=True, type=Path)
    final_parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "compare":
        result = compare(args.candidates, args.review_a, args.review_b, args.output_root)
    else:
        result = finalize(args.agreement_report, args.adjudication, args.output)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
