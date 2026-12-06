from __future__ import annotations

import argparse
import hashlib
import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]


LANES = (
    {
        "id": "formula",
        "label": "公式",
        "manifest": ROOT / "benchmarks/gold-candidates/composite-dev100-formula-blind-review-v1-20260804/manifest.json",
        "workbench": ROOT / "benchmarks/gold-candidates/composite-dev100-formula-blind-review-v1-20260804/review.html",
        "review_url": "/api/v1/research/composite-formula-blind-review",
        "adjudicator": "scripts/adjudicate_formula_multi_expert_reviews.py",
        "expected_items": 13,
    },
    {
        "id": "structure",
        "label": "表格与阅读顺序",
        "manifest": ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json",
        "workbench": ROOT / "benchmarks/gold-candidates/structure-review-40-20260805.html",
        "review_url": "/api/v1/research/structure-gold-review",
        "adjudicator": "scripts/adjudicate_region_gold_reviews.py",
        "expected_items": 40,
    },
    {
        "id": "image_semantics",
        "label": "图片语义",
        "manifest": ROOT / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json",
        "workbench": ROOT / "benchmarks/gold-candidates/image-semantics-review-20-20260804.html",
        "review_url": "/api/v1/research/image-semantics-gold-review",
        "adjudicator": "scripts/adjudicate_region_gold_reviews.py",
        "expected_items": 20,
    },
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def build(output_json: Path, output_html: Path) -> dict[str, Any]:
    lanes: list[dict[str, Any]] = []
    for config in LANES:
        manifest_path = Path(config["manifest"])
        workbench_path = Path(config["workbench"])
        manifest = _read(manifest_path)
        manifest_hash = _sha(manifest_path)
        workbench_text = workbench_path.read_text(encoding="utf-8", errors="strict")
        items = manifest.get("items", [])
        if len(items) != config["expected_items"]:
            raise ValueError(f"Unexpected item count for {config['id']}: {len(items)}")
        if manifest_hash not in workbench_text:
            raise ValueError(f"Workbench is not bound to current manifest: {config['id']}")
        lanes.append(
            {
                "id": config["id"],
                "label": config["label"],
                "items": len(items),
                "manifest": _relative(manifest_path),
                "manifest_sha256": manifest_hash,
                "workbench": _relative(workbench_path),
                "workbench_sha256": _sha(workbench_path),
                "review_url": config["review_url"],
                "adjudicator": config["adjudicator"],
                "required_independent_reviews": 2,
                "valid_independent_reviews": 0,
                "verified_items": 0,
                "score_eligible_items": 0,
                "status": "AWAITING_TWO_DISTINCT_HUMAN_REVIEWERS",
                "expected_export_names": [
                    f"{config['id']}-reviewer-a.json",
                    f"{config['id']}-reviewer-b.json",
                ],
            }
        )

    result = {
        "schema_version": "falconest-human-gold-review-center-1.0",
        "status": "HUMAN_ACTION_REQUIRED",
        "created_at": datetime.now(UTC).isoformat(),
        "total_items": sum(lane["items"] for lane in lanes),
        "verified_items": 0,
        "score_eligible_items": 0,
        "lanes": lanes,
        "roles": {
            "reviewer_a": "complete every item independently before seeing reviewer B or references",
            "reviewer_b": "complete every item independently before seeing reviewer A or references",
            "adjudicator_c": "must be distinct from A/B and sees only disagreements after comparison",
        },
        "hard_gates": {
            "distinct_reviewer_ids": True,
            "manifest_hash_match_required": True,
            "whole_lane_coverage_required": True,
            "third_reviewer_required_on_any_disagreement": True,
            "model_vote_can_replace_human": False,
            "partial_lane_can_be_scored": False,
            "development_gold_is_holdout": False,
        },
        "workflow": [
            "reviewer-a-independent-export",
            "reviewer-b-independent-export",
            "hash-and-coverage-validation",
            "exact-or-canonical-agreement",
            "distinct-third-reviewer-adjudication-if-needed",
            "gold-finalization",
            "post-gold-scoring-without-retuning-the-frozen-run",
        ],
        "claim_boundary": (
            "This center only coordinates development-Gold collection. No item is verified "
            "or score-eligible until two distinct humans agree or a distinct third human adjudicates. "
            "Model outputs, reference candidates, and model votes cannot create Gold."
        ),
    }
    output_json = output_json.resolve()
    output_html = output_html.resolve()
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_html.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    output_html.write_text(_render(result), encoding="utf-8", newline="\n")
    return result


def _render(result: dict[str, Any]) -> str:
    cards = []
    for lane in result["lanes"]:
        cards.append(
            f'''<article data-lane="{html.escape(lane["id"])}"><div class="count">0/{lane["items"]}</div><h2>{html.escape(lane["label"])}</h2>
<p>双人独立审阅；分歧由第三人裁决。当前不可计分。</p>
<a href="{html.escape(lane["review_url"])}">打开审阅工作台 →</a>
<div class="upload-box"><input class="review-file" type="file" accept="application/json,.json"><button class="upload" data-lane="{html.escape(lane["id"])}">上传并严格校验</button><pre class="upload-result">尚未上传</pre></div>
<div class="compare-box"><label>审阅者 A <input class="reviewer-a" autocomplete="off"></label><label>审阅者 B <input class="reviewer-b" autocomplete="off"></label><button class="compare">比对两份完整提交</button><pre class="compare-result">等待两名不同审阅者</pre><div class="adjudication-box" hidden><a class="adjudication-link" target="_blank">打开第三人裁决工作台</a><input class="adjudication-file" type="file" accept="application/json,.json"><button class="adjudicate">上传第三人裁决并生成 Gold</button></div></div>
<details><summary>证据绑定</summary><code>{html.escape(lane["manifest_sha256"])}</code><p>{html.escape(lane["manifest"])}</p></details></article>'''
        )
    steps = "".join(f"<li>{html.escape(step)}</li>" for step in result["workflow"])
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Human Gold 审阅中心</title><style>
body{{margin:0;background:#09131f;color:#e7f0f7;font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif}}main{{max-width:1180px;margin:auto;padding:36px}}header{{padding:26px;border:1px solid #29445c;border-radius:18px;background:linear-gradient(135deg,#10283a,#101b2b)}}h1{{margin:0 0 8px;font-size:34px}}.boundary{{color:#ffcf7a}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;margin:22px 0}}article,.workflow{{background:#101d2a;border:1px solid #29445c;border-radius:15px;padding:20px}}.count{{font:700 28px ui-monospace,Consolas;color:#65e0d4}}a,button{{display:inline-block;color:#07131f;background:#65e0d4;padding:9px 14px;border:0;border-radius:8px;text-decoration:none;font-weight:700;cursor:pointer}}code{{display:block;overflow-wrap:anywhere;color:#b8cde0}}li{{margin:8px 0}}small{{color:#91a9bd}}.upload-box,.compare-box{{margin-top:14px;padding-top:12px;border-top:1px solid #29445c}}input{{max-width:100%;margin:8px 0;padding:7px;background:#09131f;color:#e7f0f7;border:1px solid #36536b;border-radius:7px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;color:#b8cde0;font-size:12px}}#live{{margin-top:12px;color:#65e0d4}}</style></head><body><main><header><small>FALCONEST · DEVELOPMENT GOLD · EVIDENCE BOUND</small><h1>Human Gold 审阅中心</h1><p>73 项：公式 13、表格 20、阅读顺序 20、图片语义 20。</p><p class="boundary">当前 0/73 已核验，0 项可计分。禁止模型投票替代人工，禁止把开发 Gold 当作 holdout。</p><label>管理令牌（仅当本地 API 已配置）<input id="token" type="password" autocomplete="off"></label><div id="live">正在读取提交状态…</div></header><section class="grid">{''.join(cards)}</section><section class="workflow"><h2>不可跳过的闭环</h2><ol>{steps}</ol><p>审阅者 A/B 必须使用不同身份并独立导出；有任一不确定或不一致时，裁决者 C 必须与 A/B 均不同。</p></section></main><script>
const token=document.getElementById('token'),live=document.getElementById('live');token.value=sessionStorage.getItem('falconest-admin-token')||'';token.onchange=()=>sessionStorage.setItem('falconest-admin-token',token.value.trim());
const auth=()=>token.value.trim()?{{Authorization:`Bearer ${{token.value.trim()}}`}}:{{}};
async function refresh(){{const response=await fetch('/api/v1/research/human-gold-review-status');const value=await response.json();live.textContent=`提交状态：${{value.status}} · 已核验 ${{value.human_verified_items}}/${{value.total_items}} · 可计分 ${{value.score_eligible_items}} · `+value.lanes.map(x=>`${{x.id}} ${{x.distinct_reviewers}}/2审阅者`).join(' · ');}}
document.querySelectorAll('.upload').forEach(button=>button.onclick=async()=>{{const box=button.closest('.upload-box'),file=box.querySelector('.review-file').files[0],result=box.querySelector('.upload-result');if(!file){{result.textContent='请选择审阅工作台导出的 JSON';return}}const form=new FormData();form.append('lane',button.dataset.lane);form.append('file',file,file.name);button.disabled=true;try{{const response=await fetch('/api/v1/research/human-gold-review-upload',{{method:'POST',headers:auth(),body:form}}),value=await response.json();if(!response.ok)throw new Error(value.detail||`HTTP ${{response.status}}`);result.textContent=`已验收：${{value.reviewer}} · ${{value.items}}项 · SHA ${{value.payload_sha256}} · 尚未自动计分`;await refresh();}}catch(error){{result.textContent=`拒绝：${{error.message}}`;}}finally{{button.disabled=false}}}});
document.querySelectorAll('.compare').forEach(button=>button.onclick=async()=>{{const card=button.closest('article'),result=card.querySelector('.compare-result'),form=new FormData();form.append('lane',card.dataset.lane);form.append('reviewer_a',card.querySelector('.reviewer-a').value.trim());form.append('reviewer_b',card.querySelector('.reviewer-b').value.trim());button.disabled=true;try{{const response=await fetch('/api/v1/research/human-gold-review-compare',{{method:'POST',headers:auth(),body:form}}),value=await response.json();if(!response.ok)throw new Error(value.detail||`HTTP ${{response.status}}`);card.dataset.comparisonId=value.comparison_id;result.textContent=`比对完成：一致 ${{value.counts.canonical_agreements??value.counts.agreed??0}}，待裁决 ${{value.counts.requires_adjudication??0}}，Gold ${{value.human_gold_created?'已生成':'未生成'}}`;const box=card.querySelector('.adjudication-box');if(value.adjudication_url){{box.hidden=false;box.querySelector('.adjudication-link').href=value.adjudication_url}}else{{box.hidden=true}}await refresh();}}catch(error){{result.textContent=`比对失败：${{error.message}}`;}}finally{{button.disabled=false}}}});
document.querySelectorAll('.adjudicate').forEach(button=>button.onclick=async()=>{{const card=button.closest('article'),file=card.querySelector('.adjudication-file').files[0],result=card.querySelector('.compare-result');if(!file||!card.dataset.comparisonId){{result.textContent='请先完成比对并选择第三人裁决 JSON';return}}const form=new FormData();form.append('lane',card.dataset.lane);form.append('comparison_id',card.dataset.comparisonId);form.append('file',file,file.name);button.disabled=true;try{{const response=await fetch('/api/v1/research/human-gold-adjudication-upload',{{method:'POST',headers:auth(),body:form}}),value=await response.json();if(!response.ok)throw new Error(value.detail||`HTTP ${{response.status}}`);result.textContent=`裁决验收：${{value.counts.verified}}/${{value.counts.expected}} 已核验，Gold ${{value.score_eligible?'可用于开发集计分':'仍不可计分'}}`;await refresh();}}catch(error){{result.textContent=`裁决拒绝：${{error.message}}`;}}finally{{button.disabled=false}}}});refresh().catch(error=>live.textContent=`状态读取失败：${{error.message}}`);
</script></body></html>'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-json", type=Path, default=ROOT / "benchmarks/reports/human-gold-review-center-v1-20260806.json")
    parser.add_argument("--output-html", type=Path, default=ROOT / "benchmarks/gold-candidates/human-gold-review-center-v1-20260806.html")
    args = parser.parse_args()
    result = build(args.output_json, args.output_html)
    print(json.dumps({"status": result["status"], "total_items": result["total_items"], "verified_items": result["verified_items"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
