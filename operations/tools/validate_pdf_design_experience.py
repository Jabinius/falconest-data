from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
HTML_PATH = PROJECT_ROOT / "operations" / "docs" / "文档解析框架设计经验.html"


class AuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.fragment_links: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(str(values["id"]))
        href = values.get("href")
        if tag == "a" and href and href.startswith("#"):
            self.fragment_links.append(href[1:])


def main() -> int:
    text = HTML_PATH.read_bytes().decode("utf-8", errors="strict")
    required = [
        "4.12 开发集上界不能冒充自动路由",
        "4.13 用最差页聚类决定下一轮实验",
        "4.14 人工 Gold 必须形成可执行闭环",
        "4.15 无 Gold 自检适合排疑难队列",
        "4.16 完整同源评测推翻困难子集结论时",
        "4.17 区域 Gold 要先于区域专家实验",
        "4.18 Florence-2 图片语义探索：速度合格不代表内容合格",
        "4.19 图片必须拆成文字层与语义层：GLM-OCR 固定 5 图证据",
        "4.20 PaddleOCR-VL 固定 5 图：速度与非空率不能替代正确率",
        "4.21 整页强模型不一定是图片区域专家：Infinity Profile 被拒绝",
        "4.22 分段复制必须在真实浏览器和跨引擎环境执行",
        "4.23 公式“可渲染”与“语义正确”必须分轨",
        "4.24 三模型仍无法安全重建复杂二维公式时",
        "7c0fd5647b7d9dc0670820f053197167946cc26f",
        "86.7540",
        "omnidocbench-dev-mineru-3.4.4-hybrid-high-official-20260803.json",
        "omnidocbench-dev-worst-8p-method-comparison-20260803.json",
        "formula-gold-review.html",
        "region-gold-review.html",
        "gold-free-quality-probes-v2-20260803.json",
        "mineru-docling-cross-parser-complementarity-20260803.json",
        "florence-2-picture-semantics-fixed5-20260803.json",
        "glm-ocr-picture-regions-text-fixed5-20260803.json",
        "paddleocr-vl-picture-regions-fixed5-20260803.json",
        "paddleocr-vl-picture-regions-fixed5-qualitative-audit-20260803.json",
        "infinity-parser2-flash-picture-regions-fixed5-20260804.json",
        "infinity-parser2-flash-picture-regions-fixed5-qualitative-audit-20260804.json",
        "picture-region-four-provider-candidate-bundle-fixed5-20260804.json",
        "核心聚合由 8.487 秒降至 0.312 秒",
        "pdf-evaluation-coverage-v2-20260804.json",
        "segmented-copy-real-browser-100p-windows-v2-20260804.json",
        "segmented-copy-real-browser-100p-linux-three-engine-v1-20260804.json",
        "segmented-copy-real-browser-resilient-v17-actual100-windows-v1-20260805.json",
        "segmented-copy-real-browser-resilient-v17-copy-complete-v1-windows-v2-20260805.json",
        "segmented-copy-real-browser-resilient-v17-copy-complete-v1-linux-three-engine-v2-20260805.json",
        "platform-compatibility-matrix-v3-20260805.json",
        "380 KaTeX + 2 源图兜底 = 382/382",
        "4.61 复制能力必须在当前非 oracle 产物上复验",
        "4.62 Human Gold 必须提供统一操作中心",
        "human-gold-review-center-v1-20260806.json",
        "0/73已核验、0项可计分",
        "paddle-100p-formula-residual-glm-ocr-candidates-20260804.json",
        "paddle-100p-formula-residual-three-provider-mfr-audit-20260804.json",
        "paddle-vllm-045-100p-formula-boundary-repair-v4-20260804.json",
        "segmented-copy-formula-visual-fallback-v5b-windows-20260804.json",
        "380 个 KaTeX + 3 个源码局部图 = 383/383",
        "pdf-richtext-acceptance-contract-v1.json",
        "FROZEN_DEFINITION_NOT_YET_SATISFIED",
        "4.25 路由器的第一职责是限制改写权限",
        "4.40 区域残差路由必须位于主解析之后",
        "4.41 图片 OCR 必须通过相邻正文去重门",
        "4.42 图片专家输入必须保留原图与去污染双工件",
        "resilient-region-residual-diagnostic-v1-20260804.json",
        "linear-algebra-strang-100p-residual-element-comparison-v1-20260804.json",
        "3/3存在实质幻觉",
        "METADATA_ONLY_NETWORK_TIMEOUT",
        "paddle-vllm-045-100p-confidence-routed-v6-20260804.json",
        "segmented-copy-confidence-routed-v6-windows-20260804.json",
        "语义候选自动替换为 0",
        "安全通过为 0/2",
        "richHtmlSupported=false",
        "控制台错误由 3 降到 0",
        "1,868",
        "384/384",
        "直接轴仅 5/10 达到预设数量",
        '<section class="executive"',
        '<figure class="architecture"',
    ]
    missing_content = [value for value in required if value not in text]
    parser = AuditParser()
    parser.feed(text)
    missing_anchors = sorted(set(parser.fragment_links) - parser.ids)
    report = {
        "utf8": True,
        "replacement_characters": text.count("\ufffd"),
        "ids": len(parser.ids),
        "toc_links": len(parser.fragment_links),
        "missing_anchors": missing_anchors,
        "missing_content": missing_content,
        "bytes": len(text.encode("utf-8")),
    }
    print(json.dumps(report, ensure_ascii=False))
    return (
        0
        if report["replacement_characters"] == 0
        and not missing_anchors
        and not missing_content
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
