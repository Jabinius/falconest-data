#!/usr/bin/env python3
"""Freeze a prediction-blind, real cross-domain human-review queue.

The queue is deliberately development-only.  Public annotations, olmOCR test
answers, model outputs, and framework scores are not copied into the manifest
or the workbench.  Every page is rendered from its bound source PDF and is
audited against existing Gold/holdout assets by SHA-256 before selection.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import shutil
import subprocess
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterable

from pypdf import PdfReader

from pipeline.poppler import default_pdftoppm


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OMNI = ROOT / "benchmarks/external/omnidocbench-v1.7/subset-120.json"
DEFAULT_OLMOCR = ROOT / "benchmarks/external/olmocr-bench/subset-21.json"
DEFAULT_OUT = ROOT / "benchmarks/gold-candidates/real-crossdomain-human-gold-v1-20260806"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))


def safe_resolve(root: Path, value: str) -> Path:
    path = (root / value).resolve()
    if root.resolve() not in path.parents and path != root.resolve():
        raise ValueError(f"source path escapes dataset root: {value}")
    return path


def source_pdf_pages(path: Path) -> int:
    reader = PdfReader(str(path), strict=False)
    return len(reader.pages)


def file_hashes(paths: Iterable[Path]) -> tuple[set[str], set[str]]:
    pdfs: set[str] = set()
    images: set[str] = set()
    seen: set[Path] = set()
    for path in paths:
        path = path.resolve()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        suffix = path.suffix.casefold()
        if suffix not in {".pdf", ".png", ".jpg", ".jpeg", ".webp"}:
            continue
        digest = sha256_file(path)
        (pdfs if suffix == ".pdf" else images).add(digest)
    return pdfs, images


def existing_asset_hashes(output_dir: Path) -> dict[str, Any]:
    """Hash current Gold, holdout, and case assets; never the new queue itself."""

    roots = [
        ROOT / "benchmarks/gold-candidates",
        ROOT / "benchmarks/holdout",
        ROOT / "benchmarks/cases",
    ]
    files: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if output_dir.resolve() in path.resolve().parents:
                continue
            if path.is_file() and path.suffix.casefold() in {".pdf", ".png", ".jpg", ".jpeg", ".webp"}:
                files.append(path)
    pdfs, images = file_hashes(files)
    return {"file_count": len(files), "pdf_sha256": sorted(pdfs), "image_sha256": sorted(images)}


def public_dev_manifest_sha(path: Path) -> str:
    return sha256_file(path)


def omni_tags(item: dict[str, Any]) -> set[str]:
    attrs = item.get("page_attribute") or {}
    tags = {
        f"source:{attrs.get('data_source', 'unknown')}",
        f"language:{attrs.get('language', 'unknown')}",
        f"layout:{attrs.get('layout', 'unknown')}",
    }
    tags.update(f"issue:{x}" for x in attrs.get("special_issue") or [])
    for value in item.get("features") or []:
        if value.startswith(("category:", "content:", "special:")):
            tags.add(value)
    return tags


def tag_weight(tag: str) -> int:
    if tag.startswith("source:"):
        return 90
    if tag.startswith("language:"):
        return 85
    if tag.startswith("layout:"):
        return 65
    if any(token in tag.casefold() for token in ("formula", "equation", "table", "figure", "handwriting", "scan", "deformation", "transparency")):
        return 40
    return 12


def select_omni(items: list[dict[str, Any]], count: int, reserved: dict[str, set[str]], used_text: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for item in items:
        if item.get("split") != "dev":
            continue
        image = item.get("image_path")
        pdf = item.get("pdf_path")
        if not image or not pdf:
            continue
        image_path = safe_resolve(DEFAULT_OMNI.parent, image)
        pdf_path = safe_resolve(DEFAULT_OMNI.parent, pdf)
        if not image_path.is_file() or not pdf_path.is_file():
            continue
        image_sha = sha256_file(image_path)
        pdf_sha = sha256_file(pdf_path)
        if image_sha in reserved["images"] or pdf_sha in reserved["pdfs"]:
            continue
        if item["id"] in used_text:
            continue
        if source_pdf_pages(pdf_path) != 1:
            continue
        enriched = dict(item)
        enriched["_image_path"] = image_path
        enriched["_pdf_path"] = pdf_path
        enriched["_image_sha"] = image_sha
        enriched["_pdf_sha"] = pdf_sha
        enriched["_tags"] = omni_tags(item)
        candidates.append(enriched)
    if len(candidates) < count:
        raise ValueError(f"only {len(candidates)} unique Omni development pages available; need {count}")

    frequencies = Counter(tag for item in candidates for tag in item["_tags"])
    selected: list[dict[str, Any]] = []
    covered: set[str] = set()
    remaining = sorted(candidates, key=lambda x: x["id"])
    while remaining and len(selected) < count:
        ranked = []
        for item in remaining:
            new = item["_tags"] - covered
            novelty = sum(tag_weight(tag) * (4 if frequencies[tag] == 1 else 1) for tag in new)
            richness = len(item["_tags"])
            ranked.append((novelty, richness, item["id"], item))
        _, _, _, winner = max(ranked, key=lambda x: (x[0], x[1], x[2]))
        selected.append(winner)
        covered.update(winner["_tags"])
        remaining.remove(winner)
    return selected


def select_olmocr(items: list[dict[str, Any]], reserved: dict[str, set[str]], used_text: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        if item.get("split") != "dev":
            continue
        category = str(item.get("category") or "unknown")
        grouped[category].append(item)
    selected: list[dict[str, Any]] = []
    for category in sorted(grouped):
        chosen = None
        for item in sorted(grouped[category], key=lambda x: x["id"]):
            path = safe_resolve(DEFAULT_OLMOCR.parent, str(item["local_path"]))
            if not path.is_file() or item["id"] in used_text:
                continue
            pdf_sha = sha256_file(path)
            if pdf_sha in reserved["pdfs"] or source_pdf_pages(path) != 1:
                continue
            chosen = dict(item)
            chosen["_pdf_path"] = path
            chosen["_pdf_sha"] = pdf_sha
            break
        if chosen is None:
            raise ValueError(f"no unique one-page olmOCR development sample for {category}")
        selected.append(chosen)
    return selected


def render_page(pdf: Path, destination: Path, temporary: Path) -> None:
    executable = default_pdftoppm()
    if executable is None:
        raise RuntimeError("pdftoppm is required to render the blind review queue")
    prefix = temporary / destination.stem
    command = [str(executable), "-f", "1", "-l", "1", "-singlefile", "-png", "-r", "144", str(pdf), str(prefix)]
    subprocess.run(command, check=True, capture_output=True, text=True)
    rendered = prefix.with_suffix(".png")
    if not rendered.is_file():
        raise RuntimeError(f"pdftoppm did not create {rendered}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(rendered, destination)


def item_record(item: dict[str, Any], corpus: str, category: str, image: Path, pdf: Path) -> dict[str, Any]:
    attrs = item.get("page_attribute") or {}
    tags = sorted(item.get("_tags") or [])
    if corpus == "omnidocbench":
        public_metadata = {
            "source": attrs.get("data_source", "unknown"),
            "language": attrs.get("language", "unknown"),
            "layout": attrs.get("layout", "unknown"),
            "special_issue": list(attrs.get("special_issue") or []),
            "feature_tags": tags,
        }
        source_id = item["id"]
        dataset = "opendatalab/OmniDocBench v1.7"
    else:
        # category is the only olmOCR annotation retained; test payloads are never copied.
        public_metadata = {"category": category}
        source_id = item["id"]
        dataset = "allenai/olmocr-bench"
    record = {
        "id": f"{corpus}-{hashlib.sha1(source_id.encode('utf-8')).hexdigest()[:12]}",
        "corpus": corpus,
        "dataset": dataset,
        "source_id": source_id,
        "source_pdf": rel(pdf),
        "source_pdf_sha256": sha256_file(pdf),
        "rendered_image": rel(image),
        "rendered_image_sha256": sha256_file(image),
        "page_count": 1,
        "public_metadata": public_metadata,
        "review_contract": {
            "visible_text": "",
            "reading_order": [],
            "rtl_notes": "",
            "formulas_latex": [],
            "tables_markdown": [],
            "images": [],
            "layout_notes": "",
        },
        "score_eligible": False,
        "human_verified": False,
    }
    if corpus == "omnidocbench":
        record["source_asset_image"] = rel(item["_image_path"])
        record["source_asset_image_sha256"] = item["_image_sha"]
    return record


def render_workbench(manifest: dict[str, Any], output: Path) -> None:
    cards = []
    for index, item in enumerate(manifest["items"], start=1):
        metadata = html.escape(json.dumps(item["public_metadata"], ensure_ascii=False, separators=(",", ":")))
        cards.append(
            f'''<article class="item" data-id="{html.escape(item["id"])}"><header><span>{index:02d}</span><h2>{html.escape(item["id"])}</h2><small>{html.escape(item["corpus"])} · {html.escape(item["source_id"])}</small></header>
<img loading="lazy" src="assets/{html.escape(Path(item["rendered_image"]).name)}" alt="仅供人工转录的 PDF 页面渲染图">
<details><summary>选择元数据（不含参考答案）</summary><code>{metadata}</code></details>
<label>可见文本（逐字，包括页眉页脚）<textarea data-field="visible_text"></textarea></label>
<label>阅读顺序（JSON 数组；按视觉阅读顺序分段）<textarea data-field="reading_order">[]</textarea></label>
<label>公式 LaTeX（JSON 数组；无公式填 []）<textarea data-field="formulas_latex">[]</textarea></label>
<label>表格 Markdown（JSON 数组；无表格填 []）<textarea data-field="tables_markdown">[]</textarea></label>
<label>图片/图注语义（JSON 数组；无图片填 []）<textarea data-field="images">[]</textarea></label>
<label>RTL、布局和不确定项说明<textarea data-field="layout_notes"></textarea></label></article>'''
        )
    manifest_hash = manifest["manifest_file_sha256"]
    output.write_text(
        f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>真实跨域 Human Gold 盲审 v1</title><style>
body{{margin:0;background:#08131f;color:#e7f0f7;font:15px/1.55 system-ui,"Microsoft YaHei",sans-serif}}main{{max-width:1200px;margin:auto;padding:28px}}h1{{margin:0 0 8px}}.banner{{padding:18px;border:1px solid #35536a;border-radius:14px;background:#11283a;color:#cce3ef}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px;margin-top:18px}}.item{{background:#10202e;border:1px solid #2d4b61;border-radius:14px;padding:15px}}.item header{{display:grid;grid-template-columns:32px 1fr;gap:2px 8px;align-items:center}}.item header span{{grid-row:span 2;color:#64e0d3;font:700 24px ui-monospace}}h2{{font-size:15px;margin:0;overflow-wrap:anywhere}}small,code{{color:#9ab3c6;overflow-wrap:anywhere}}img{{display:block;width:100%;max-height:720px;object-fit:contain;background:#fff;margin:12px 0;border-radius:6px}}label{{display:block;margin-top:10px;color:#c8dae6}}textarea{{box-sizing:border-box;width:100%;min-height:70px;margin-top:4px;padding:8px;color:#e7f0f7;background:#08131f;border:1px solid #38566d;border-radius:7px;font:13px/1.45 ui-monospace,Consolas,monospace}}details{{margin:8px 0}}button{{margin-top:18px;background:#64e0d3;border:0;border-radius:8px;padding:10px 16px;font-weight:700;cursor:pointer}}#download,#upload{{margin-right:8px}}#uploadStatus{{white-space:pre-wrap;color:#9ab3c6}}</style></head><body><main><section class="banner"><h1>真实跨域 Human Gold · 双人独立盲审</h1><p>24 个真实开发页：OmniDocBench 17 + olmOCR 7。当前不是 Gold、不是 holdout、不可计分。</p><p>本工作台只展示 PDF 渲染图和粗粒度选择元数据；不得查看其他审阅者、公共测试答案、模型候选或参考标注。清单 SHA-256：<code>{manifest_hash}</code></p><label>本审阅者唯一身份（必填）<input id="reviewer" autocomplete="off" placeholder="例如 reviewer-a"></label><label>本地管理令牌（若服务端配置则填写）<input id="token" type="password" autocomplete="off"></label></section><section class="grid">{''.join(cards)}</section><button id="download">导出本审阅者 JSON</button><button id="upload">上传当前 JSON 到本地 API</button><pre id="uploadStatus">尚未上传</pre></main><script>
const manifestHash={json.dumps(manifest_hash)};const makePayload=()=>{{const reviewer=document.getElementById('reviewer').value.trim();if(!reviewer)throw new Error('请先填写唯一审阅者身份');const items=[...document.querySelectorAll('.item')].map(card=>{{const values={{}};card.querySelectorAll('[data-field]').forEach(x=>{{let value=x.value;if(['reading_order','formulas_latex','tables_markdown','images'].includes(x.dataset.field)){{try{{value=JSON.parse(value||'[]')}}catch{{throw new Error(card.dataset.id+' 的 '+x.dataset.field+' 不是合法 JSON')}}}}values[x.dataset.field]=value}});return{{id:card.dataset.id,review_contract:values}}}});return{{schema_version:'real-crossdomain-human-gold-review-submission-1.0',queue_manifest_sha256:manifestHash,reviewer_id:reviewer,independent:true,items}}}};document.getElementById('download').onclick=()=>{{try{{const blob=new Blob([JSON.stringify(makePayload(),null,2)+'\\n'],{{type:'application/json'}});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='real-crossdomain-reviewer.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}}catch(error){{alert(error.message)}}}};document.getElementById('upload').onclick=async()=>{{const status=document.getElementById('uploadStatus');try{{const payload=makePayload();const form=new FormData();form.append('file',new Blob([JSON.stringify(payload,null,2)+'\\n'],{{type:'application/json'}}),'real-crossdomain-reviewer.json');const token=document.getElementById('token').value.trim();const response=await fetch('http://127.0.0.1:8790/api/v1/research/real-crossdomain-human-gold-upload',{{method:'POST',headers:token?{{Authorization:'Bearer '+token}}:{{}},body:form}});const value=await response.json();if(!response.ok)throw new Error(value.detail||('HTTP '+response.status));status.textContent='已上传：'+value.reviewer+' · '+value.items+'项 · SHA '+value.payload_sha256+' · 尚未生成Gold';}}catch(error){{status.textContent='拒绝：'+error.message}}}};
</script></body></html>''',
        encoding="utf-8",
        newline="\n",
    )


def build(omni_path: Path, olmocr_path: Path, output_dir: Path, omni_count: int = 17) -> dict[str, Any]:
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    assets = output_dir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    reserved_info = existing_asset_hashes(output_dir)
    reserved_pdfs = set(reserved_info["pdf_sha256"])
    reserved_images = set(reserved_info["image_sha256"])

    omni = read_json(omni_path)
    olmocr = read_json(olmocr_path)
    omni_items = list(omni.get("items") or [])
    olmocr_items = list(olmocr.get("items") or [])
    if not omni_items or not olmocr_items:
        raise ValueError("subset manifests must contain items")
    # Same-corpus holdout overlap is forbidden even if a holdout asset was not materialized.
    for item in omni_items:
        if item.get("split") == "holdout":
            for key in ("image_path", "pdf_path"):
                path_value = item.get(key)
                if path_value:
                    path = safe_resolve(omni_path.parent, path_value)
                    if path.is_file():
                        (reserved_images if key == "image_path" else reserved_pdfs).add(sha256_file(path))
    for item in olmocr_items:
        if item.get("split") == "holdout" and item.get("local_path"):
            path = safe_resolve(olmocr_path.parent, item["local_path"])
            if path.is_file():
                reserved_pdfs.add(sha256_file(path))
    reserved = {"pdfs": reserved_pdfs, "images": reserved_images}
    candidate_text = "\n".join(
        path.read_text(encoding="utf-8-sig", errors="ignore")
        for path in (ROOT / "benchmarks/gold-candidates").rglob("*.json")
        if output_dir.resolve() not in path.resolve().parents
    )
    selected_omni = select_omni(omni_items, omni_count, reserved, candidate_text)
    selected_olmocr = select_olmocr(olmocr_items, reserved, candidate_text)
    selected: list[tuple[dict[str, Any], str, str]] = [
        (item, "omnidocbench", "omnidocbench") for item in selected_omni
    ] + [(item, "olmocr", str(item["category"])) for item in selected_olmocr]

    records: list[dict[str, Any]] = []
    render_tmp_root = ROOT / "tmp/pdfs"
    render_tmp_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="real-crossdomain-", dir=str(render_tmp_root)) as temporary_name:
        temporary = Path(temporary_name)
        for item, corpus, category in selected:
            pdf = item["_pdf_path"]
            stable_id = f"{corpus}-{hashlib.sha1(str(item['id']).encode('utf-8')).hexdigest()[:12]}"
            image = assets / f"{stable_id}.png"
            render_page(pdf, image, temporary)
            record = item_record(item, corpus, category, image, pdf)
            if record["id"] != stable_id:
                raise AssertionError("stable ID mismatch")
            records.append(record)

    ids = [x["id"] for x in records]
    pdf_digests = [x["source_pdf_sha256"] for x in records]
    image_digests = [x["rendered_image_sha256"] for x in records]
    if len(set(ids)) != len(ids) or len(set(pdf_digests)) != len(pdf_digests) or len(set(image_digests)) != len(image_digests):
        raise AssertionError("queue contains duplicate IDs or source files")
    for record in records:
        if record["source_pdf_sha256"] in reserved_pdfs:
            raise AssertionError(f"holdout/Gold PDF overlap: {record['id']}")
        if record.get("source_asset_image_sha256", record["rendered_image_sha256"]) in reserved_images:
            raise AssertionError(f"holdout/Gold image overlap: {record['id']}")
    manifest = {
        "schema_version": "falconest-real-crossdomain-human-gold-1.0",
        "status": "AWAITING_TWO_INDEPENDENT_REVIEWERS",
        "created_at": datetime.now(UTC).isoformat(),
        "benchmark": {
            "omnidocbench_manifest": rel(omni_path),
            "omnidocbench_manifest_sha256": public_dev_manifest_sha(omni_path),
            "olmocr_manifest": rel(olmocr_path),
            "olmocr_manifest_sha256": public_dev_manifest_sha(olmocr_path),
        },
        "selection": {
            "omnidocbench_development_pages": omni_count,
            "olmocr_one_per_development_category": len(selected_olmocr),
            "total_pages": len(records),
            "method": "deterministic coarse metadata diversity plus one-per-category coverage",
            "uses_model_output": False,
            "uses_framework_score": False,
            "uses_public_reference_answer": False,
            "uses_olmocr_tests": False,
        },
        "holdout": False,
        "derived_page_count": 0,
        "independent_page_count": len(records),
        "human_verified": 0,
        "score_eligible": 0,
        "review_policy": {
            "required_independent_reviewers": 2,
            "third_reviewer_on_any_disagreement": True,
            "model_vote_can_replace_human": False,
            "full_queue_coverage_required": True,
            "reviewer_a_must_not_see_reviewer_b": True,
            "public_answers_revealed_after_independent_draft": False,
        },
        "answer_leakage_audit": {
            "omnidocbench_annotations_copied": False,
            "olmocr_tests_copied": False,
            "model_predictions_copied": False,
            "reference_candidates_copied": False,
            "review_contracts_are_blank": True,
        },
        "reserved_asset_audit": {
            "scanned_existing_assets": reserved_info.get("file_count", 0),
            "reserved_pdf_hashes": len(reserved_pdfs),
            "reserved_image_hashes": len(reserved_images),
            "selected_pdf_overlap": 0,
            "selected_image_overlap": 0,
        },
        "items": records,
        "claim_boundary": "真实开发集盲审扩展，不是 holdout。两名不同人工独立提交并完成分歧裁决前，所有项目都不可计分；模型输出和公共答案不能生成 Gold。",
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    manifest["manifest_file_sha256"] = sha256_file(manifest_path)
    (output_dir / "manifest.sha256").write_text(manifest["manifest_file_sha256"] + "\n", encoding="ascii", newline="\n")
    render_workbench(manifest, output_dir / "review.html")
    (output_dir / "selection-summary.json").write_text(
        json.dumps({"items": len(records), "corpora": Counter(x["corpus"] for x in records), "manifest_file_sha256": manifest["manifest_file_sha256"]}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--omni", type=Path, default=DEFAULT_OMNI)
    parser.add_argument("--olmocr", type=Path, default=DEFAULT_OLMOCR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--omni-count", type=int, default=17)
    args = parser.parse_args()
    result = build(args.omni.resolve(), args.olmocr.resolve(), args.output_dir.resolve(), args.omni_count)
    print(json.dumps({"status": result["status"], "items": len(result["items"]), "manifest_file_sha256": result["manifest_file_sha256"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
