from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium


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
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _data_url(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode(
        "ascii"
    )


def _safe_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-")[:120]


def _formula_selections(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("semantic_role") != "formula_specialist_supplement":
            continue
        reasons: list[str] = []
        if isinstance(block.get("formula_visual_fallback"), dict):
            reasons.append("source-visual-fallback-required")
        if block.get("formula_repairs"):
            reasons.append("deterministic-syntax-repair-applied")
        if block.get("page") == 26:
            reasons.append("native-undecodable-glyph-reference-page")
        if reasons:
            selected.append({**block, "review_selection_reasons": reasons})
    return selected


def _crop_formulas(
    source: Path,
    blocks: list[dict[str, Any]],
    assets: Path,
) -> list[dict[str, Any]]:
    document = pdfium.PdfDocument(str(source))
    page_cache: dict[int, Any] = {}
    records: list[dict[str, Any]] = []
    try:
        for block in blocks:
            page_number = int(block["page"])
            bbox = [float(value) for value in block["bbox"]]
            provenance = block.get("provenance") or {}
            source_width = float(provenance["source_page_width"])
            source_height = float(provenance["source_page_height"])
            if page_number not in page_cache:
                page = document[page_number - 1]
                bitmap = page.render(scale=260 / 72)
                page_cache[page_number] = (page, bitmap, bitmap.to_pil())
            image = page_cache[page_number][2]
            padding = 12
            crop_box = (
                max(0, round(bbox[0] * image.width / source_width) - padding),
                max(0, round(bbox[1] * image.height / source_height) - padding),
                min(image.width, round(bbox[2] * image.width / source_width) + padding),
                min(image.height, round(bbox[3] * image.height / source_height) + padding),
            )
            destination = assets / f"{_safe_name(str(block['id']))}-source.png"
            crop = image.crop(crop_box)
            crop.save(destination, format="PNG")
            records.append(
                {
                    "id": str(block["id"]),
                    "kind": "formula",
                    "page": page_number,
                    "crop": _relative(destination),
                    "crop_sha256": _sha(destination),
                    "pixel_width": crop.width,
                    "pixel_height": crop.height,
                    "candidate_latex": str(block.get("latex") or ""),
                    "candidate_latex_source": block.get("latex_source"),
                    "formula_repairs": block.get("formula_repairs", []),
                    "selection_reasons": block["review_selection_reasons"],
                    "provenance": provenance,
                    "score_eligible": False,
                }
            )
    finally:
        for page, bitmap, _image in page_cache.values():
            bitmap.close()
            page.close()
        document.close()
    return records


def _block_text(block: dict[str, Any]) -> str:
    if block.get("type") == "formula":
        return f"[FORMULA] {block.get('latex') or ''}"
    if block.get("type") == "table":
        return str(block.get("table", {}).get("markdown") or "")
    return str(block.get("markdown") or block.get("text") or "")


def _text_supplements(
    run_dir: Path,
    document: dict[str, Any],
    assets: Path,
) -> list[dict[str, Any]]:
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    supplements = [
        item
        for item in blocks
        if item.get("semantic_role") == "native_text_coverage_supplement"
    ]
    records = []
    for supplement in supplements:
        page = int(supplement["page"])
        source_facsimile = run_dir / "raw" / "facsimile" / f"page-{page:04d}.png"
        destination = assets / f"text-supplement-p{page:03d}-source.png"
        destination.write_bytes(source_facsimile.read_bytes())
        primary_blocks = [
            item
            for item in blocks
            if item.get("page") == page
            and item is not supplement
            and item.get("semantic_role") != "formula_specialist_supplement"
        ]
        primary_text = "\n\n".join(
            value
            for value in (_block_text(item).strip() for item in primary_blocks)
            if value
        )
        records.append(
            {
                "id": f"native-text-supplement-p{page:03d}",
                "kind": "text_supplement",
                "page": page,
                "source_page_image": _relative(destination),
                "source_page_sha256": _sha(destination),
                "primary_text": primary_text,
                "supplement_text": str(
                    supplement.get("markdown") or supplement.get("text") or ""
                ),
                "coverage_supplement": supplement.get("coverage_supplement", {}),
                "selection_reasons": ["native-text-coverage-probe-severe-omission"],
                "score_eligible": False,
            }
        )
    return records


def _render(manifest: dict[str, Any], manifest_path: Path, output: Path) -> None:
    payload = json.loads(json.dumps(manifest, ensure_ascii=False))
    for item in payload["items"]:
        asset = ROOT / str(item.get("crop") or item.get("source_page_image"))
        item["image_data_url"] = _data_url(asset)
    payload["manifest"] = _relative(manifest_path)
    payload["manifest_sha256"] = _sha(manifest_path)
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape("Resilient PDF v1.2 独立人工 Gold 审核")
    page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>:root{{--ink:#132238;--muted:#617086;--line:#d8e1eb;--paper:#fff;--bg:#eef3f8;--accent:#087d77;--warn:#9a5200}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}main{{max-width:1180px;margin:auto;padding:26px 18px 90px}}header,.card{{background:var(--paper);border:1px solid var(--line);border-radius:15px;box-shadow:0 8px 24px #15304a10}}header{{padding:22px}}h1{{margin:0 0 8px}}.warn{{color:var(--warn);font-weight:700}}.meta,.grid{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}label{{display:block;color:var(--muted);font-size:13px}}input,textarea,select{{width:100%;padding:9px;border:1px solid #b8c5d4;border-radius:8px;background:white}}textarea{{min-height:130px;font:13px/1.45 ui-monospace,Consolas,monospace}}.card{{padding:18px;margin:14px 0}}.top{{display:flex;justify-content:space-between;gap:12px}}.tag{{background:#e4f4f2;color:#075e59;border-radius:99px;padding:4px 9px;font-size:12px}}img{{display:block;max-width:100%;max-height:720px;margin:14px auto;border:1px solid var(--line)}}details{{margin-top:10px}}pre{{white-space:pre-wrap;word-break:break-word;background:#f5f8fb;padding:12px;border-radius:8px;max-height:360px;overflow:auto}}.actions{{position:sticky;bottom:10px;background:#132238;color:white;padding:14px 17px;border-radius:13px;display:flex;justify-content:space-between;align-items:center}}button{{background:#51d2c8;color:#082f2c;border:0;border-radius:8px;padding:10px 16px;font-weight:700}}@media(max-width:760px){{.meta,.grid{{grid-template-columns:1fr}}}}</style></head><body><main>
<header><h1>{title}</h1><p>先查看源图独立判断，再展开候选。公式必须人工转录；文本补充页必须判断“是否必要、是否正确、顺序是否合理”。</p><p class="warn">本页不自动生成或晋级 Gold。必须由两名独立审核者分别导出；分歧需要第三人裁决。</p><div class="meta"><label>审核者标识<input id="reviewer" placeholder="reviewer-a"></label><label>审核轮次<input id="round" value="independent-1"></label></div></header><section id="items"></section><div class="actions"><span id="status"></span><button id="export">导出独立审核 JSON</button></div></main><script>
const source={encoded};const root=document.getElementById('items');const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
source.items.forEach((item,index)=>{{const formula=item.kind==='formula';const candidate=formula?item.candidate_latex:`主结果：\n${{item.primary_text}}\n\n补充结果：\n${{item.supplement_text}}`;root.insertAdjacentHTML('beforeend',`<article class="card" data-id="${{esc(item.id)}}" data-kind="${{item.kind}}"><div class="top"><h2>${{index+1}}. ${{esc(item.id)}}</h2><span class="tag">第 ${{item.page}} 页 · ${{formula?'公式':'文本补充'}}</span></div><p>入队原因：${{esc(item.selection_reasons.join('；'))}}</p><img src="${{item.image_data_url}}" alt="第 ${{item.page}} 页源证据"><div class="grid"><label>${{formula?'独立精确 LaTeX 转录':'审核结论与纠正文本'}}<textarea class="transcription" placeholder="必须只依据源图填写"></textarea></label><div><label>结论<select class="decision"><option value="">请选择</option>${{formula?'<option value="VERIFIED">已核验，可作为真值</option><option value="UNCERTAIN">仍有歧义</option>':'<option value="NEEDED_AND_CORRECT">补充必要且正确</option><option value="NEEDED_BUT_INCORRECT">补充必要但不正确</option><option value="REDUNDANT">补充冗余</option><option value="UNCERTAIN">仍有歧义</option>'}}</select></label><label>阅读顺序/重复/歧义备注<textarea class="notes"></textarea></label></div></div><details><summary>完成独立判断后查看自动候选</summary><pre>${{esc(candidate)}}</pre></details></article>`);}});
function collect(){{return [...document.querySelectorAll('.card')].map(c=>({{id:c.dataset.id,kind:c.dataset.kind,decision:c.querySelector('.decision').value,transcription:c.querySelector('.transcription').value.trim(),notes:c.querySelector('.notes').value.trim()}}))}}function refresh(){{const x=collect(),done=x.filter(i=>i.decision).length;document.getElementById('status').textContent=`已给结论 ${{done}}/${{x.length}}`}}document.addEventListener('input',refresh);document.addEventListener('change',refresh);refresh();
document.getElementById('export').onclick=()=>{{const reviewer=document.getElementById('reviewer').value.trim(),items=collect();if(!reviewer){{alert('请填写审核者标识');return}}if(items.some(i=>!i.decision||(i.kind==='formula'&&i.decision==='VERIFIED'&&!i.transcription))){{alert('每项必须给结论；已核验公式必须填写独立转录');return}}const review={{schema_version:'resilient-v1.2-human-review-v1',reviewer,review_round:document.getElementById('round').value.trim(),reviewed_at:new Date().toISOString(),candidate_manifest:source.manifest,candidate_sha256:source.manifest_sha256,source_sha256:source.source_sha256,items}};const blob=new Blob([JSON.stringify(review,null,2)+'\n'],{{type:'application/json'}}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`resilient-v12-review-${{reviewer.replace(/[^a-zA-Z0-9_-]+/g,'_')}}.json`;a.click();URL.revokeObjectURL(a.href)}};
</script></body></html>'''
    output.write_text(page, encoding="utf-8", newline="\n")


def build(run_dir: Path, output_root: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    output_root = output_root.resolve()
    manifest_path = output_root / "manifest.json"
    review_path = output_root / "review.html"
    assets = output_root / "assets"
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite review queue: {output_root}")
    assets.mkdir(parents=True)
    document = _read(run_dir / "document.json")
    run = _read(run_dir / "run.json")
    source_pdf = Path(str(run["source"])).resolve()
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    formulas = _crop_formulas(source_pdf, _formula_selections(blocks), assets)
    text_supplements = _text_supplements(run_dir, document, assets)
    manifest = {
        "schema_version": "resilient-v1.2-human-review-queue-v1",
        "status": "AWAITING_TWO_INDEPENDENT_REVIEWERS",
        "created_at": datetime.now(UTC).isoformat(),
        "source_run": _relative(run_dir),
        "source_pdf": _relative(source_pdf),
        "source_sha256": _sha(source_pdf),
        "gold_used": False,
        "score_eligible": False,
        "holdout": False,
        "selection": {
            "formula": (
                "all v1.2 formula source fallbacks, deterministic syntax repairs, "
                "and formula candidates on the native-undecodable-glyph reference page"
            ),
            "text": "all six severe native-text coverage supplement pages",
        },
        "counts": {
            "formula": len(formulas),
            "text_supplement": len(text_supplements),
            "total": len(formulas) + len(text_supplements),
        },
        "items": [*formulas, *text_supplements],
        "review_policy": {
            "independent_reviewers_required": 2,
            "candidate_hidden_until_manual_expansion": True,
            "adjudication_required_on_disagreement": True,
            "automatic_promotion": False,
        },
        "claim_boundary": (
            "This is a development review queue, not Gold. Items become score-eligible "
            "only after two independent reviews agree or a third reviewer adjudicates."
        ),
    }
    _write(manifest_path, manifest)
    _render(manifest, manifest_path, review_path)
    result = {
        "manifest": str(manifest_path),
        "review": str(review_path),
        "counts": manifest["counts"],
        "review_bytes": review_path.stat().st_size,
    }
    print(json.dumps(result, ensure_ascii=False))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    args = parser.parse_args()
    build(args.run_dir, args.output_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
