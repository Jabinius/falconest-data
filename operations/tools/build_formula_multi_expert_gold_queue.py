from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import secrets
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
LABELS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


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
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _candidate_rows(item: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [
        {
            "source": "baseline",
            "latex": str(item.get("source_latex") or "").strip(),
            "diagnostics": {
                "structural_risks": item.get("source_structural_risks", []),
            },
        }
    ]
    deterministic = item.get("deterministic_candidate")
    if isinstance(deterministic, dict) and deterministic.get("candidate_latex"):
        rows.append(
            {
                "source": "deterministic",
                "latex": str(deterministic["candidate_latex"]).strip(),
                "diagnostics": deterministic,
            }
        )
    for source, candidate in sorted((item.get("experts") or {}).items()):
        if not isinstance(candidate, dict):
            continue
        latex = str(candidate.get("candidate_latex") or "").strip()
        if latex:
            rows.append(
                {
                    "source": str(source),
                    "latex": latex,
                    "diagnostics": candidate,
                }
            )
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not row["latex"]:
            continue
        entry = grouped.setdefault(
            row["latex"],
            {"latex": row["latex"], "sources": [], "diagnostics": []},
        )
        entry["sources"].append(row["source"])
        entry["diagnostics"].append(row["diagnostics"])
    return list(grouped.values())


def _blind_order(
    candidates: list[dict[str, Any]], job_id: str, blinding_key: str
) -> list[dict[str, Any]]:
    return sorted(
        candidates,
        key=lambda row: hashlib.sha256(
            f"{blinding_key}\0{job_id}\0{row['latex']}".encode("utf-8")
        ).digest(),
    )


def build(
    consensus_path: Path,
    crop_manifest_path: Path,
    output_root: Path,
    *,
    blinding_key: str | None = None,
) -> dict[str, Any]:
    consensus_path = consensus_path.resolve()
    crop_manifest_path = crop_manifest_path.resolve()
    output_root = output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite frozen queue: {output_root}")
    consensus = _read(consensus_path)
    crop_manifest = _read(crop_manifest_path)
    crops = {
        str(row["job_id"]): row
        for row in crop_manifest.get("rendered_regions", [])
        if isinstance(row, dict) and row.get("role") == "residual-formula"
    }
    items = consensus.get("items", [])
    if len(items) != 13:
        raise ValueError(f"Expected the frozen 13 formula items, got {len(items)}")
    if set(crops) != {str(item["job_id"]) for item in items}:
        raise ValueError("Consensus items and frozen formula crops do not match")
    assets = output_root / "assets"
    assets.mkdir(parents=True)
    key = blinding_key or secrets.token_hex(32)
    public_items: list[dict[str, Any]] = []
    sealed_items: list[dict[str, Any]] = []
    crop_root = crop_manifest_path.parent / "crops"
    for item in items:
        job_id = str(item["job_id"])
        crop = crops[job_id]
        source_asset = crop_root / str(crop["asset"])
        if _sha(source_asset) != str(crop["sha256"]):
            raise ValueError(f"Crop SHA-256 mismatch: {job_id}")
        destination = assets / f"{job_id}.png"
        shutil.copyfile(source_asset, destination)
        ordered = _blind_order(_candidate_rows(item), job_id, key)
        if len(ordered) > len(LABELS):
            raise ValueError(f"Too many candidates: {job_id}")
        public_candidates = []
        sealed_candidates = []
        for index, candidate in enumerate(ordered):
            label = f"候选 {LABELS[index]}"
            public_candidates.append({"label": label, "latex": candidate["latex"]})
            sealed_candidates.append(
                {
                    "label": label,
                    "latex": candidate["latex"],
                    "sources": candidate["sources"],
                    "diagnostics": candidate["diagnostics"],
                }
            )
        public_items.append(
            {
                "job_id": job_id,
                "block_id": str(item["block_id"]),
                "page": int(item["page"]),
                "kind": str(item["kind"]),
                "crop": _relative(destination),
                "crop_sha256": _sha(destination),
                "pixel_width": int(crop["pixel_width"]),
                "pixel_height": int(crop["pixel_height"]),
                "candidate_count": len(public_candidates),
                "candidates": public_candidates,
                "requires_independent_transcription": True,
                "score_eligible": False,
            }
        )
        sealed_items.append(
            {
                "job_id": job_id,
                "block_id": str(item["block_id"]),
                "candidates": sealed_candidates,
            }
        )
    sealed_path = output_root / "sealed-candidate-map.json"
    _write(
        sealed_path,
        {
            "schema_version": "falconest-formula-blind-map-1.0",
            "status": "SEALED_NOT_FOR_REVIEWERS",
            "created_at": datetime.now(UTC).isoformat(),
            "blinding_key": key,
            "consensus_report": _relative(consensus_path),
            "items": sealed_items,
        },
    )
    manifest_path = output_root / "manifest.json"
    manifest = {
        "schema_version": "falconest-formula-blind-review-queue-1.0",
        "status": "AWAITING_TWO_INDEPENDENT_REVIEWERS",
        "created_at": datetime.now(UTC).isoformat(),
        "source_sha256": crop_manifest.get("source_sha256"),
        "consensus_report_sha256": _sha(consensus_path),
        "crop_manifest_sha256": _sha(crop_manifest_path),
        "sealed_candidate_map_sha256": _sha(sealed_path),
        "gold_used_to_build_queue": False,
        "human_verified": False,
        "score_eligible": False,
        "holdout": False,
        "automatic_replacement_allowed": False,
        "counts": {
            "items": len(public_items),
            "candidates": sum(row["candidate_count"] for row in public_items),
            "near_consensus_items": int(
                consensus.get("summary", {}).get(
                    "jobs_with_any_two_expert_near_consensus", 0
                )
            ),
            "no_near_consensus_items": int(
                consensus.get("summary", {}).get("jobs_without_near_consensus", 0)
            ),
        },
        "items": public_items,
        "review_policy": {
            "independent_reviewers_required": 2,
            "reviewers_must_be_distinct": True,
            "candidate_sources_hidden": True,
            "independent_transcription_before_candidate_inspection": True,
            "adjudication_required_on_disagreement": True,
            "uncertain_items_require_adjudication": True,
            "automatic_promotion": False,
        },
        "claim_boundary": (
            "This development queue is not Gold and has no accuracy score. A formula "
            "becomes score-eligible only after two distinct independent reviewers agree "
            "on an exact transcription or a third reviewer adjudicates the disagreement."
        ),
    }
    _write(manifest_path, manifest)
    review_path = output_root / "review.html"
    _render_review(manifest, manifest_path, review_path)
    result = {
        "manifest": str(manifest_path),
        "review": str(review_path),
        "sealed_map": str(sealed_path),
        "items": len(public_items),
        "candidates": manifest["counts"]["candidates"],
    }
    print(json.dumps(result, ensure_ascii=False))
    return result


def _data_url(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode(
        "ascii"
    )


def _render_review(
    manifest: dict[str, Any], manifest_path: Path, output: Path
) -> None:
    payload = json.loads(json.dumps(manifest, ensure_ascii=False))
    for item in payload["items"]:
        item["image_data_url"] = _data_url(ROOT / item["crop"])
    payload["manifest"] = _relative(manifest_path)
    payload["manifest_sha256"] = _sha(manifest_path)
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape("13 项公式残差 · 双人匿名 Gold 审核")
    page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>:root{{--ink:#142033;--muted:#607086;--line:#d7e0e9;--paper:#fff;--bg:#edf3f7;--accent:#087d77;--warn:#9a5200}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}main{{max-width:1180px;margin:auto;padding:24px 18px 90px}}header,.card{{background:var(--paper);border:1px solid var(--line);border-radius:15px;box-shadow:0 8px 24px #15304a10}}header,.card{{padding:20px}}.card{{margin:14px 0}}h1{{margin:0 0 8px}}.warn{{color:var(--warn);font-weight:700}}.meta,.grid{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}label{{display:block;color:var(--muted);font-size:13px}}input,textarea,select{{width:100%;padding:9px;border:1px solid #b8c5d4;border-radius:8px;background:white}}textarea{{min-height:120px;font:13px/1.45 ui-monospace,Consolas,monospace}}img{{display:block;max-width:100%;max-height:520px;margin:14px auto;border:1px solid var(--line);image-rendering:auto}}.candidate{{border:1px solid var(--line);border-radius:9px;margin:8px 0;padding:10px;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,Consolas,monospace}}.actions{{position:sticky;bottom:10px;background:#142033;color:white;padding:14px 17px;border-radius:13px;display:flex;justify-content:space-between;align-items:center}}button{{background:#51d2c8;color:#082f2c;border:0;border-radius:8px;padding:10px 16px;font-weight:700}}details[open]{{border-left:4px solid var(--accent);padding-left:12px}}@media(max-width:760px){{.meta,.grid{{grid-template-columns:1fr}}}}</style></head><body><main>
<header><h1>{title}</h1><p>只看源图完成独立精确 LaTeX 转录，然后再展开匿名候选。候选来源已从本页面和公开清单中移除。</p><p class="warn">本页不是 Gold，也不计算准确率。两位审核者必须独立导出；不一致或不确定项必须由第三人仲裁。</p><div class="meta"><label>审核者标识<input id="reviewer" placeholder="reviewer-a"></label><label>独立轮次<input id="round" value="independent-1" readonly></label></div></header><section id="items"></section><div class="actions"><span id="status"></span><button id="export">导出独立审核 JSON</button></div></main><script>
const source={encoded};const root=document.getElementById('items');const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
source.items.forEach((item,index)=>{{const candidates=item.candidates.map(x=>`<div class="candidate"><b>${{esc(x.label)}}</b><br>${{esc(x.latex)}}</div>`).join('');root.insertAdjacentHTML('beforeend',`<article class="card" data-id="${{esc(item.job_id)}}"><h2>${{index+1}}. 第 ${{item.page}} 页 · ${{esc(item.kind)}}</h2><img src="${{item.image_data_url}}" alt="第 ${{item.page}} 页公式源裁剪"><div class="grid"><label>仅依据源图的精确 LaTeX 转录<textarea class="transcription" placeholder="先独立填写，不要先展开候选"></textarea></label><div><label>结论<select class="decision"><option value="">请选择</option><option value="VERIFIED">清晰，可核验</option><option value="UNCERTAIN">源图仍有歧义</option></select></label><label>歧义或版面说明<textarea class="notes"></textarea></label></div></div><details><summary>完成独立转录后，查看 ${{item.candidate_count}} 个匿名候选</summary>${{candidates}}<label>最接近的候选（可留空）<select class="closest"><option value="">无/不判断</option>${{item.candidates.map(x=>`<option>${{esc(x.label)}}</option>`).join('')}}</select></label></details></article>`);}});
function collect(){{return [...document.querySelectorAll('.card')].map(c=>({{job_id:c.dataset.id,decision:c.querySelector('.decision').value,transcription:c.querySelector('.transcription').value.trim(),closest_candidate:c.querySelector('.closest').value,notes:c.querySelector('.notes').value.trim()}}))}}function refresh(){{const x=collect(),done=x.filter(i=>i.decision&&i.transcription).length;document.getElementById('status').textContent=`完整填写 ${{done}}/${{x.length}}`}}document.addEventListener('input',refresh);document.addEventListener('change',refresh);refresh();
document.getElementById('export').onclick=()=>{{const reviewer=document.getElementById('reviewer').value.trim(),items=collect();if(!reviewer){{alert('请填写审核者标识');return}}if(items.some(i=>!i.decision||!i.transcription)){{alert('每项必须填写独立转录和结论；不确定项也要记录可辨认内容');return}}const review={{schema_version:'falconest-formula-independent-review-1.0',reviewer,review_round:'independent-1',reviewed_at:new Date().toISOString(),candidate_manifest:source.manifest,candidate_manifest_sha256:source.manifest_sha256,source_sha256:source.source_sha256,items}};const blob=new Blob([JSON.stringify(review,null,2)+'\n'],{{type:'application/json'}}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`formula-blind-review-${{reviewer.replace(/[^a-zA-Z0-9_-]+/g,'_')}}.json`;a.click();URL.revokeObjectURL(a.href)}};
</script></body></html>'''
    output.write_text(page, encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--consensus", required=True, type=Path)
    parser.add_argument("--crop-manifest", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--blinding-key")
    args = parser.parse_args()
    build(
        args.consensus,
        args.crop_manifest,
        args.output_root,
        blinding_key=args.blinding_key,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
