from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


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


def _clean_transcription(value: Any) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _validate_review(
    review: dict[str, Any], manifest_path: Path, manifest: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    if review.get("schema_version") != "falconest-formula-independent-review-1.0":
        raise ValueError("Unsupported independent review schema")
    reviewer = str(review.get("reviewer") or "").strip()
    if not reviewer:
        raise ValueError("Reviewer identity is required")
    if review.get("candidate_manifest_sha256") != _sha(manifest_path):
        raise ValueError(f"Manifest SHA mismatch for reviewer {reviewer}")
    if review.get("source_sha256") != manifest.get("source_sha256"):
        raise ValueError(f"Source SHA mismatch for reviewer {reviewer}")
    expected = {str(item["job_id"]) for item in manifest.get("items", [])}
    rows: dict[str, dict[str, Any]] = {}
    for item in review.get("items", []):
        if not isinstance(item, dict):
            raise ValueError(f"Invalid review item for reviewer {reviewer}")
        job_id = str(item.get("job_id") or "")
        if job_id in rows:
            raise ValueError(f"Duplicate review item {job_id}")
        decision = str(item.get("decision") or "")
        transcription = _clean_transcription(item.get("transcription"))
        if decision not in {"VERIFIED", "UNCERTAIN"} or not transcription:
            raise ValueError(f"Incomplete review item {job_id}")
        rows[job_id] = {**item, "transcription": transcription}
    if set(rows) != expected:
        missing = sorted(expected - set(rows))
        extra = sorted(set(rows) - expected)
        raise ValueError(f"Review item set mismatch: missing={missing}, extra={extra}")
    return rows


def compare(
    manifest_path: Path,
    review_a_path: Path,
    review_b_path: Path,
    output_root: Path,
) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    review_a_path = review_a_path.resolve()
    review_b_path = review_b_path.resolve()
    output_root = output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite review comparison: {output_root}")
    manifest = _read(manifest_path)
    review_a = _read(review_a_path)
    review_b = _read(review_b_path)
    reviewer_a = str(review_a.get("reviewer") or "").strip()
    reviewer_b = str(review_b.get("reviewer") or "").strip()
    if reviewer_a.casefold() == reviewer_b.casefold():
        raise ValueError("The two independent reviewers must be distinct")
    rows_a = _validate_review(review_a, manifest_path, manifest)
    rows_b = _validate_review(review_b, manifest_path, manifest)
    manifest_items = {str(item["job_id"]): item for item in manifest["items"]}
    agreed: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for job_id, source in manifest_items.items():
        left = rows_a[job_id]
        right = rows_b[job_id]
        exact = (
            left["decision"] == "VERIFIED"
            and right["decision"] == "VERIFIED"
            and left["transcription"] == right["transcription"]
        )
        row = {
            "job_id": job_id,
            "block_id": source["block_id"],
            "page": source["page"],
            "kind": source["kind"],
            "crop": source["crop"],
            "crop_sha256": source["crop_sha256"],
            "review_a": {
                "decision": left["decision"],
                "transcription": left["transcription"],
                "notes": str(left.get("notes") or ""),
            },
            "review_b": {
                "decision": right["decision"],
                "transcription": right["transcription"],
                "notes": str(right.get("notes") or ""),
            },
        }
        if exact:
            agreed.append(
                {
                    "job_id": job_id,
                    "block_id": source["block_id"],
                    "page": source["page"],
                    "crop_sha256": source["crop_sha256"],
                    "gold_latex": left["transcription"],
                    "basis": "two-distinct-reviewers-exact-agreement",
                }
            )
        else:
            pending.append(row)
    output_root.mkdir(parents=True)
    report_path = output_root / "agreement-report.json"
    report = {
        "schema_version": "falconest-formula-review-agreement-1.0",
        "status": "AWAITING_ADJUDICATION" if pending else "TWO_REVIEWER_AGREEMENT_COMPLETE",
        "created_at": datetime.now(UTC).isoformat(),
        "manifest": _relative(manifest_path),
        "manifest_sha256": _sha(manifest_path),
        "reviewers": [reviewer_a, reviewer_b],
        "review_sha256": [_sha(review_a_path), _sha(review_b_path)],
        "counts": {
            "items": len(manifest_items),
            "exact_agreements": len(agreed),
            "requires_adjudication": len(pending),
        },
        "agreed_items": agreed,
        "pending_items": pending,
        "human_verified": not pending,
        "score_eligible": not pending,
        "automatic_model_replacement_allowed": False,
        "claim_boundary": (
            "Only exact transcriptions independently marked VERIFIED by two distinct "
            "reviewers are accepted. Whitespace or semantic similarity is not auto-merged."
        ),
    }
    _write(report_path, report)
    adjudication_path = output_root / "adjudication.html"
    _render_adjudication(report, report_path, adjudication_path)
    result = {
        "report": str(report_path),
        "adjudication": str(adjudication_path),
        **report["counts"],
        "status": report["status"],
    }
    print(json.dumps(result, ensure_ascii=False))
    return result


def _data_url(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode(
        "ascii"
    )


def _render_adjudication(
    report: dict[str, Any], report_path: Path, output: Path
) -> None:
    payload = json.loads(json.dumps(report, ensure_ascii=False))
    for item in payload["pending_items"]:
        item["image_data_url"] = _data_url(ROOT / item["crop"])
    payload["agreement_report"] = _relative(report_path)
    payload["agreement_report_sha256"] = _sha(report_path)
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape("公式 Gold 分歧仲裁")
    page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>body{{margin:auto;max-width:1100px;padding:24px;background:#eef3f7;color:#142033;font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}header,article{{background:white;border:1px solid #d7e0e9;border-radius:14px;padding:20px;margin:14px 0}}img{{display:block;max-width:100%;max-height:520px;margin:12px auto}}pre{{white-space:pre-wrap;word-break:break-word;background:#f4f7fa;padding:10px}}textarea,select,input{{width:100%;padding:9px;margin:5px 0 12px}}textarea{{min-height:110px;font-family:ui-monospace,Consolas,monospace}}button{{padding:10px 16px;background:#51d2c8;border:0;border-radius:8px;font-weight:700}}</style></head><body><header><h1>{title}</h1><p>只处理两位独立审核者不一致或至少一人不确定的项目。仲裁者必须依据源图给出最终转录，不能按多数模型投票。</p><label>仲裁者标识<input id="reviewer"></label></header><section id="items"></section><button id="export">导出仲裁 JSON</button><script>
const source={encoded};const root=document.getElementById('items');const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));source.pending_items.forEach((item,index)=>root.insertAdjacentHTML('beforeend',`<article data-id="${{esc(item.job_id)}}"><h2>${{index+1}}. 第 ${{item.page}} 页</h2><img src="${{item.image_data_url}}"><h3>独立转录 1</h3><pre>${{esc(item.review_a.transcription)}}</pre><h3>独立转录 2</h3><pre>${{esc(item.review_b.transcription)}}</pre><label>最终结论<select class="decision"><option value="">请选择</option><option value="VERIFIED">可确定</option><option value="UNRESOLVED">源图仍无法确定</option></select></label><label>最终 LaTeX / 可辨认内容<textarea class="transcription"></textarea></label><label>仲裁说明<textarea class="notes"></textarea></label></article>`));document.getElementById('export').onclick=()=>{{const reviewer=document.getElementById('reviewer').value.trim(),items=[...document.querySelectorAll('article')].map(x=>({{job_id:x.dataset.id,decision:x.querySelector('.decision').value,transcription:x.querySelector('.transcription').value.trim(),notes:x.querySelector('.notes').value.trim()}}));if(!reviewer||items.some(x=>!x.decision||!x.transcription)){{alert('请填写仲裁者和全部项目');return}}const value={{schema_version:'falconest-formula-adjudication-review-1.0',reviewer,reviewed_at:new Date().toISOString(),agreement_report:source.agreement_report,agreement_report_sha256:source.agreement_report_sha256,items}};const blob=new Blob([JSON.stringify(value,null,2)+'\n'],{{type:'application/json'}}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`formula-adjudication-${{reviewer.replace(/[^a-zA-Z0-9_-]+/g,'_')}}.json`;a.click();URL.revokeObjectURL(a.href)}};</script></body></html>'''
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
    if adjudication.get("schema_version") != "falconest-formula-adjudication-review-1.0":
        raise ValueError("Unsupported adjudication schema")
    if adjudication.get("agreement_report_sha256") != _sha(agreement_report_path):
        raise ValueError("Agreement report SHA mismatch")
    reviewer = str(adjudication.get("reviewer") or "").strip()
    if not reviewer or reviewer.casefold() in {
        str(value).casefold() for value in report.get("reviewers", [])
    }:
        raise ValueError("Adjudicator must be distinct from both independent reviewers")
    expected = {str(item["job_id"]) for item in report.get("pending_items", [])}
    rows: dict[str, dict[str, Any]] = {}
    for item in adjudication.get("items", []):
        job_id = str(item.get("job_id") or "")
        decision = str(item.get("decision") or "")
        transcription = _clean_transcription(item.get("transcription"))
        if job_id in rows or decision not in {"VERIFIED", "UNRESOLVED"} or not transcription:
            raise ValueError(f"Invalid adjudication item {job_id}")
        rows[job_id] = {**item, "transcription": transcription}
    if set(rows) != expected:
        raise ValueError("Adjudication item set mismatch")
    items = list(report.get("agreed_items", []))
    unresolved = []
    pending_by_id = {str(item["job_id"]): item for item in report["pending_items"]}
    for job_id, row in rows.items():
        source = pending_by_id[job_id]
        if row["decision"] == "VERIFIED":
            items.append(
                {
                    "job_id": job_id,
                    "block_id": source["block_id"],
                    "page": source["page"],
                    "crop_sha256": source["crop_sha256"],
                    "gold_latex": row["transcription"],
                    "basis": "third-reviewer-adjudication",
                }
            )
        else:
            unresolved.append(
                {
                    "job_id": job_id,
                    "transcription": row["transcription"],
                    "notes": str(row.get("notes") or ""),
                }
            )
    items.sort(key=lambda item: str(item["job_id"]))
    value = {
        "schema_version": "falconest-formula-human-gold-1.0",
        "status": "VERIFIED" if not unresolved else "PARTIAL_UNRESOLVED",
        "created_at": datetime.now(UTC).isoformat(),
        "agreement_report_sha256": _sha(agreement_report_path),
        "adjudication_sha256": _sha(adjudication_path),
        "reviewers": [*report.get("reviewers", []), reviewer],
        "counts": {
            "expected": int(report.get("counts", {}).get("items") or 0),
            "verified": len(items),
            "unresolved": len(unresolved),
        },
        "items": items,
        "unresolved_items": unresolved,
        "human_verified": not unresolved,
        "score_eligible": not unresolved,
        "automatic_model_replacement_allowed": False,
        "claim_boundary": (
            "This Gold covers only the frozen 13-item development formula residual set. "
            "It is not holdout evidence and does not prove universal PDF accuracy."
        ),
    }
    _write(output_path, value)
    print(json.dumps(value["counts"], ensure_ascii=False))
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("--manifest", required=True, type=Path)
    compare_parser.add_argument("--review-a", required=True, type=Path)
    compare_parser.add_argument("--review-b", required=True, type=Path)
    compare_parser.add_argument("--output-root", required=True, type=Path)
    final_parser = sub.add_parser("finalize")
    final_parser.add_argument("--agreement-report", required=True, type=Path)
    final_parser.add_argument("--adjudication", required=True, type=Path)
    final_parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "compare":
        compare(args.manifest, args.review_a, args.review_b, args.output_root)
    else:
        finalize(args.agreement_report, args.adjudication, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
