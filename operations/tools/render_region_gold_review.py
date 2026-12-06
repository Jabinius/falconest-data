from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATES = ROOT / "benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"
DEFAULT_OUTPUT = ROOT / "benchmarks/gold-candidates/region-gold-review.html"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def data_url(path: Path) -> str:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def build_payload(candidate_path: Path) -> dict[str, Any]:
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    items = []
    for item in candidate["items"]:
        asset = ROOT / item["visual"]["path"]
        items.append(
            {
                "id": item["id"],
                "axis": item["axis"],
                "page_id": item["page_id"],
                "attributes": item["attributes"],
                "visual_sha256": sha256_file(asset),
                "visual_data_url": data_url(asset),
                "reference_candidate": item["reference_candidate"],
            }
        )
    return {
        "schema_version": "1.0",
        "candidate_manifest": str(candidate_path.relative_to(ROOT)).replace("\\", "/"),
        "candidate_sha256": sha256_file(candidate_path),
        "source_annotation_sha256": candidate["source_annotation_sha256"],
        "items": items,
    }


def render(candidate_path: Path, output_path: Path) -> Path:
    payload = build_payload(candidate_path)
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    document = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="falconest-review-schema" content="1.0"><title>区域 Gold 独立审阅工作台</title><style>
:root{{--ink:#172033;--muted:#667085;--line:#d9e0ea;--paper:#fff;--bg:#f4f7fb;--accent:#0a6c74;--warn:#9a5b00}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}main{{max-width:1180px;margin:auto;padding:28px 20px 90px}}header,.card{{background:var(--paper);border:1px solid var(--line);border-radius:16px;box-shadow:0 8px 24px #22304a0d}}header{{padding:24px;margin-bottom:18px}}h1{{margin:0 0 8px;font-size:28px}}h2{{font-size:18px;margin:0}}p{{margin:6px 0}}.boundary{{color:var(--warn);font-weight:700}}.meta{{display:grid;grid-template-columns:1fr 1fr 2fr;gap:10px;margin-top:18px}}label{{display:block;color:var(--muted);font-size:13px}}input,textarea,select{{width:100%;border:1px solid #bbc6d5;border-radius:9px;padding:9px;background:#fff;color:var(--ink)}}.filters{{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}}.filters button{{background:#e8eef6;color:#27364d}}.filters button.active{{background:#0a6c74;color:white}}.card{{padding:20px;margin:14px 0}}.top{{display:flex;justify-content:space-between;gap:12px;align-items:center}}.tag{{font:12px ui-monospace,monospace;background:#e8f3f4;color:#07545a;padding:4px 8px;border-radius:99px}}img{{display:block;max-width:100%;max-height:520px;margin:14px auto;border:1px solid var(--line);background:#fff}}.grid{{display:grid;grid-template-columns:2fr 1fr;gap:14px}}textarea{{min-height:150px;font:14px/1.45 ui-monospace,SFMono-Regular,Consolas,monospace}}details{{margin-top:12px;color:var(--muted)}}pre{{max-height:320px;overflow:auto;white-space:pre-wrap;word-break:break-word;background:#f7f9fc;padding:12px;border-radius:9px}}.instructions{{padding:10px 12px;border-left:4px solid var(--accent);background:#f2faf9;margin:12px 0}}.actions{{position:sticky;bottom:10px;background:#172033;color:#fff;padding:15px 18px;border-radius:14px;display:flex;justify-content:space-between;align-items:center;gap:14px;box-shadow:0 12px 30px #17203355}}button{{border:0;border-radius:9px;padding:10px 16px;font-weight:700;cursor:pointer}}button.primary{{background:#45d0c3;color:#082c2e}}#status{{font-size:13px}}@media(max-width:760px){{.meta,.grid{{grid-template-columns:1fr}}.actions{{align-items:stretch;flex-direction:column}}}}
</style></head><body><main><header><h1>区域 Gold 独立审阅工作台</h1><p>覆盖表格、阅读顺序和图片语义。先依据图像独立填写，再展开公开标注或 caption；避免锚定偏差。</p><p class="boundary">这是开发集复核材料，不是 holdout。至少两名不同审阅者一致，或经独立裁决后才可计分；页面不会自动晋级任何工具。</p><div class="meta"><label>审阅者标识<input id="reviewer" autocomplete="off" placeholder="例如 reviewer-a"></label><label>轮次<input id="round" value="independent-1"></label><label>候选清单 SHA-256<input id="manifestHash" readonly></label></div></header><div class="filters" id="filters"></div><section id="items"></section><div class="actions"><span id="status">尚未完成</span><button class="primary" id="export">导出独立审阅 JSON</button></div></main><script>
const source={encoded};const axisLabels={{table:'表格',reading_order:'阅读顺序',image_semantics:'图片语义'}};const prompts={{table:'填写能忠实表达行列、合并单元格、文本与公式的规范 HTML。',reading_order:'填写逗号分隔的 anno_id 阅读序列（标识可能是数字或 box_id_0）；不要按坐标机械排序。',image_semantics:'填写 JSON：{{"literal_description":"只描述可见内容","facts":["必要事实1"],"visible_text":"图内可见文字"}}。不得推断图外事实。'}};const placeholders={{table:'<table>...</table>',reading_order:'12, box_id_0, 18',image_semantics:'{{"literal_description":"...","facts":["..."],"visible_text":"..."}}'}};document.getElementById('manifestHash').value=source.candidate_sha256;const root=document.getElementById('items');const esc=(v)=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));source.items.forEach((item,index)=>{{root.insertAdjacentHTML('beforeend',`<article class="card" data-id="${{esc(item.id)}}" data-axis="${{item.axis}}"><div class="top"><h2>${{index+1}}. ${{esc(item.page_id)}}</h2><span class="tag">${{axisLabels[item.axis]}}</span></div><div class="instructions">${{prompts[item.axis]}}</div><img src="${{item.visual_data_url}}" alt="${{axisLabels[item.axis]}}审阅图"><div class="grid"><label>独立真值<textarea class="transcription" spellcheck="false" placeholder="${{esc(placeholders[item.axis])}}"></textarea></label><div><label>结论<select class="decision"><option value="">请选择</option><option value="VERIFIED">已核验，可作为真值</option><option value="UNCERTAIN">图像不足或仍有歧义</option></select></label><label>备注<input class="notes" placeholder="歧义、版面或事实说明"></label></div></div><details><summary>完成独立初稿后查看辅助候选（可能造成锚定偏差）</summary><pre>${{esc(JSON.stringify(item.reference_candidate,null,2))}}</pre></details></article>`);}});const filters=document.getElementById('filters');[['all','全部'],...Object.entries(axisLabels)].forEach(([axis,label],i)=>{{filters.insertAdjacentHTML('beforeend',`<button data-filter="${{axis}}" class="${{i===0?'active':''}}">${{label}}</button>`);}});filters.onclick=(event)=>{{const button=event.target.closest('button');if(!button)return;document.querySelectorAll('#filters button').forEach(x=>x.classList.toggle('active',x===button));document.querySelectorAll('.card').forEach(x=>x.hidden=button.dataset.filter!=='all'&&x.dataset.axis!==button.dataset.filter);}};function collect(){{return [...document.querySelectorAll('.card')].map(card=>({{id:card.dataset.id,axis:card.dataset.axis,decision:card.querySelector('.decision').value,transcription:card.querySelector('.transcription').value.trim(),notes:card.querySelector('.notes').value.trim()}}));}}function refresh(){{const items=collect(),done=items.filter(x=>x.decision&&(x.decision==='UNCERTAIN'||x.transcription)).length;document.getElementById('status').textContent=`已完成 ${{done}}/${{items.length}}；不确定项不会进入 Gold`;}}document.addEventListener('input',refresh);document.addEventListener('change',refresh);refresh();document.getElementById('export').onclick=()=>{{const reviewer=document.getElementById('reviewer').value.trim();const items=collect();if(!reviewer){{alert('请填写审阅者标识');return}}if(items.some(x=>!x.decision||(x.decision==='VERIFIED'&&!x.transcription))){{alert('每项都必须给出结论；已核验项必须填写真值');return}}const review={{schema_version:'1.0',review_type:'INDEPENDENT_REGION_GOLD_REVIEW',reviewer,review_round:document.getElementById('round').value.trim(),reviewed_at:new Date().toISOString(),candidate_manifest:source.candidate_manifest,candidate_sha256:source.candidate_sha256,source_annotation_sha256:source.source_annotation_sha256,items}};const blob=new Blob([JSON.stringify(review,null,2)+'\n'],{{type:'application/json'}});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`region-gold-review-${{reviewer.replace(/[^a-zA-Z0-9_-]+/g,'_')}}.json`;a.click();URL.revokeObjectURL(a.href)}};
</script></body></html>'''
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render standalone region Gold review page.")
    parser.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = render(args.candidates.resolve(), args.output.resolve())
    print(json.dumps({"output": str(output), "bytes": output.stat().st_size}, ensure_ascii=False))


if __name__ == "__main__":
    main()
