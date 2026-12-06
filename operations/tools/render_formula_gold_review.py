from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATES = (
    ROOT
    / "benchmarks"
    / "gold-candidates"
    / "linear-algebra-formula-failures-5p-20260803.json"
)
DEFAULT_OUTPUT = ROOT / "benchmarks" / "gold-candidates" / "formula-gold-review.html"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_data_url(path: Path) -> str:
    suffix = path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def build_payload(candidate_path: Path) -> dict:
    source = json.loads(candidate_path.read_text(encoding="utf-8"))
    items = []
    for item in source.get("items", []):
        crop_path = ROOT / str(item["crop"])
        items.append(
            {
                "id": item["id"],
                "source_page": item["source_page"],
                "diagnostic_page": item["diagnostic_page"],
                "expected_kind": item["expected_kind"],
                "crop_sha256": sha256_file(crop_path),
                "crop_data_url": image_data_url(crop_path),
                "candidate": item.get("source_visual_candidate")
                or item.get("source_visual_candidates"),
            }
        )
    return {
        "schema_version": "1.0",
        "candidate_manifest": str(candidate_path.relative_to(ROOT)).replace("\\", "/"),
        "candidate_sha256": sha256_file(candidate_path),
        "source_pdf": source["source_pdf"],
        "source_sha256": source["source_sha256"],
        "diagnostic_pdf": source["diagnostic_pdf"],
        "diagnostic_pdf_sha256": source["diagnostic_pdf_sha256"],
        "items": items,
    }


def render(candidate_path: Path, output_path: Path) -> Path:
    payload = build_payload(candidate_path)
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape("公式 Gold 独立审阅工作台")
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="falconest-review-schema" content="1.0"><title>{title}</title>
<style>
:root{{--ink:#172033;--muted:#667085;--line:#d9e0ea;--paper:#fff;--bg:#f4f7fb;--accent:#0a6c74;--warn:#9a5b00}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}
main{{max-width:1120px;margin:auto;padding:28px 20px 80px}}header,.card{{background:var(--paper);border:1px solid var(--line);border-radius:16px;box-shadow:0 8px 24px #22304a0d}}
header{{padding:24px;margin-bottom:18px}}h1{{margin:0 0 8px;font-size:28px}}h2{{font-size:18px;margin:0}}p{{margin:6px 0}}.boundary{{color:var(--warn);font-weight:700}}
.meta{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:18px}}label{{display:block;color:var(--muted);font-size:13px}}input,textarea,select{{width:100%;border:1px solid #bbc6d5;border-radius:9px;padding:9px;background:#fff;color:var(--ink)}}
.card{{padding:20px;margin:14px 0}}.top{{display:flex;justify-content:space-between;gap:12px;align-items:center}}.tag{{font:12px ui-monospace,monospace;background:#e8f3f4;color:#07545a;padding:4px 8px;border-radius:99px}}
img{{display:block;max-width:100%;max-height:360px;margin:14px auto;border:1px solid var(--line);background:#fff}}
.grid{{display:grid;grid-template-columns:2fr 1fr;gap:14px}}textarea{{min-height:110px;font:14px/1.45 ui-monospace,SFMono-Regular,Consolas,monospace}}details{{margin-top:12px;color:var(--muted)}}pre{{white-space:pre-wrap;word-break:break-word;background:#f7f9fc;padding:12px;border-radius:9px}}
.actions{{position:sticky;bottom:10px;background:#172033;color:#fff;padding:15px 18px;border-radius:14px;display:flex;justify-content:space-between;align-items:center;gap:14px;box-shadow:0 12px 30px #17203355}}button{{border:0;border-radius:9px;padding:10px 16px;font-weight:700;cursor:pointer}}button.primary{{background:#45d0c3;color:#082c2e}}#status{{font-size:13px}}
@media(max-width:760px){{.meta,.grid{{grid-template-columns:1fr}}.actions{{align-items:stretch;flex-direction:column}}}}
</style></head><body><main>
<header><h1>{title}</h1><p>先只看裁剪图独立转录；完成初稿后，才展开辅助候选。每个区域必须明确标为“已核验”或“不确定”。</p>
<p class="boundary">本页面不会自动晋级候选。至少两名不同审阅者逐项完全一致，或经第三人裁决后，才可生成可计分 Gold。</p>
<div class="meta"><label>审阅者标识<input id="reviewer" autocomplete="off" placeholder="例如 reviewer-a"></label><label>审阅轮次<input id="round" value="independent-1"></label><label>候选清单 SHA-256<input id="manifestHash" readonly></label></div></header>
<section id="items"></section>
<div class="actions"><span id="status">尚未完成</span><button class="primary" id="export">导出独立审阅 JSON</button></div>
</main><script>
const source={encoded};
document.getElementById('manifestHash').value=source.candidate_sha256;
const root=document.getElementById('items');
const esc=(value)=>String(value??'').replace(/[&<>\"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"'":'&#39;'}}[c]));
source.items.forEach((item,index)=>{{
 const candidate=Array.isArray(item.candidate)?item.candidate.join('\\n\\n'):item.candidate;
 root.insertAdjacentHTML('beforeend',`<article class="card" data-id="${{esc(item.id)}}"><div class="top"><h2>${{index+1}}. ${{esc(item.id)}}</h2><span class="tag">源页 ${{item.source_page}} · ${{esc(item.expected_kind)}}</span></div><img src="${{item.crop_data_url}}" alt="${{esc(item.id)}} 公式区域"><div class="grid"><label>精确转录（LaTeX 或含行内公式的完整文本）<textarea class="transcription" spellcheck="false" placeholder="独立观察图片后填写"></textarea></label><div><label>结论<select class="decision"><option value="">请选择</option><option value="VERIFIED">已核验，可作为真值</option><option value="UNCERTAIN">图像不足或仍有歧义</option></select></label><label>备注<input class="notes" placeholder="歧义、版面或符号说明"></label></div></div><details><summary>完成独立初稿后查看辅助候选（会造成锚定偏差）</summary><pre>${{esc(candidate)}}</pre></details></article>`);
}});
function collect(){{return [...document.querySelectorAll('.card')].map(card=>({{id:card.dataset.id,decision:card.querySelector('.decision').value,transcription:card.querySelector('.transcription').value.trim(),notes:card.querySelector('.notes').value.trim()}}));}}
function refresh(){{const items=collect(),done=items.filter(x=>x.decision && (x.decision==='UNCERTAIN'||x.transcription)).length;document.getElementById('status').textContent=`已完成 ${{done}}/${{items.length}}；不确定项不会进入 Gold`;}}
document.addEventListener('input',refresh);document.addEventListener('change',refresh);refresh();
document.getElementById('export').onclick=()=>{{const reviewer=document.getElementById('reviewer').value.trim();const items=collect();if(!reviewer){{alert('请填写审阅者标识');return}}if(items.some(x=>!x.decision||(x.decision==='VERIFIED'&&!x.transcription))){{alert('每项都必须给出结论；已核验项必须填写转录');return}}const review={{schema_version:'1.0',review_type:'INDEPENDENT_FORMULA_TRANSCRIPTION',reviewer,review_round:document.getElementById('round').value.trim(),reviewed_at:new Date().toISOString(),candidate_manifest:source.candidate_manifest,candidate_sha256:source.candidate_sha256,source_sha256:source.source_sha256,diagnostic_pdf_sha256:source.diagnostic_pdf_sha256,items}};const blob=new Blob([JSON.stringify(review,null,2)+'\\n'],{{type:'application/json'}});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`formula-review-${{reviewer.replace(/[^a-zA-Z0-9_-]+/g,'_')}}.json`;a.click();URL.revokeObjectURL(a.href)}};
</script></body></html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render a standalone formula Gold review page.")
    parser.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = render(args.candidates.resolve(), args.output.resolve())
    print(json.dumps({"output": str(output), "bytes": output.stat().st_size}, ensure_ascii=False))


if __name__ == "__main__":
    main()
