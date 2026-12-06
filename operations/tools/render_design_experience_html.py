from __future__ import annotations

import argparse
import html
import re
from pathlib import Path

from markdown_it import MarkdownIt


HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def slugify(value: str, used: set[str]) -> str:
    base = re.sub(r"[^\w\u3400-\u9fff-]+", "-", value.casefold()).strip("-")
    base = base or "section"
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def prepare_markdown(value: str) -> tuple[str, list[tuple[int, str, str]]]:
    headings: list[tuple[int, str, str]] = []
    used: set[str] = set()
    rendered: list[str] = []
    in_fence = False
    for line in value.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            rendered.append(line)
            continue
        match = HEADING.match(line) if not in_fence else None
        if not match:
            rendered.append(line)
            continue
        level = len(match.group(1))
        title = match.group(2)
        slug = slugify(re.sub(r"[`*_]", "", title), used)
        headings.append((level, title, slug))
        rendered.append(
            f'<h{level} id="{html.escape(slug, quote=True)}">'
            f'{html.escape(title)}</h{level}>'
        )
    return "\n".join(rendered), headings


def architecture_svg() -> str:
    return """
<figure class="architecture" aria-labelledby="architecture-caption">
  <svg viewBox="0 0 1160 430" role="img" aria-label="本地 PDF 高保真转换框架">
    <defs>
      <linearGradient id="flow" x1="0" x2="1"><stop stop-color="#22c55e"/><stop offset="1" stop-color="#38bdf8"/></linearGradient>
      <filter id="shadow"><feDropShadow dx="0" dy="6" stdDeviation="8" flood-opacity=".16"/></filter>
      <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" fill="#64748b"/></marker>
    </defs>
    <rect x="18" y="30" width="150" height="72" rx="16" class="node source"/><text x="93" y="61">PDF 输入审计</text><text x="93" y="83" class="sub">哈希 · 字体 · 对象</text>
    <rect x="225" y="30" width="160" height="72" rx="16" class="node"/><text x="305" y="61">页面/区域路由</text><text x="305" y="83" class="sub">原生 · 扫描 · 混合</text>
    <rect x="448" y="12" width="200" height="72" rx="16" class="node good"/><text x="548" y="43">确定性对象快路径</text><text x="548" y="65" class="sub">文本 · 链接 · 表单 · 样式</text>
    <rect x="448" y="112" width="200" height="72" rx="16" class="node warn"/><text x="548" y="143">选择性专用模型</text><text x="548" y="165" class="sub">OCR · 公式 · 表格 · 图像</text>
    <rect x="716" y="62" width="190" height="72" rx="16" class="node"/><text x="811" y="93">多候选文档图</text><text x="811" y="115" class="sub">坐标 · 来源 · 冲突</text>
    <rect x="966" y="62" width="176" height="72" rx="16" class="node"/><text x="1054" y="93">约束与单调门</text><text x="1054" y="115" class="sub">零回退 · 可弃权</text>
    <rect x="684" y="260" width="210" height="92" rx="18" class="node output"/><text x="789" y="294">可编辑富文本</text><text x="789" y="318" class="sub">HTML · JSON · Markdown</text><text x="789" y="339" class="sub">分段复制 · 无远程依赖</text>
    <rect x="932" y="260" width="210" height="92" rx="18" class="node output"/><text x="1037" y="294">逐页原貌与审计</text><text x="1037" y="318" class="sub">渲染图 · SHA-256</text><text x="1037" y="339" class="sub">requires_review</text>
    <path d="M168 66H225M385 66H448M385 66C420 66 414 148 448 148M648 48C684 48 681 98 716 98M648 148C684 148 681 98 716 98M906 98H966M1054 134V216H789V260M1054 134V260" class="edge"/>
    <rect x="18" y="270" width="568" height="86" rx="18" class="evidence"/>
    <text x="42" y="301" class="evidence-title">严格证据边界</text>
    <text x="42" y="326" class="evidence-text">合成开发集 720/720 ≠ 任意 PDF 100%</text>
    <text x="42" y="349" class="evidence-text">缺页、超时、乱码、Gold 争议全部保留；holdout 未运行</text>
  </svg>
  <figcaption id="architecture-caption">推荐架构：便宜且可判定的对象层优先，昂贵模型只处理不确定区域；语义输出与原貌证据分离。</figcaption>
</figure>
"""


def dashboard_summary() -> str:
    return """
<section class="executive" aria-label="当前关键证据">
  <article><strong>720 / 720</strong><span>v1.2 合成语义事实</span><small>17 页完整 Gold；非公开、非 holdout</small></article>
  <article><strong>400 / 400</strong><span>长文档连续页</span><small>2,000 块 / 2,000 复制控件</small></article>
  <article><strong>3.34 s</strong><span>每 100 页墙钟</span><small>born-digital 热环境；预算 1,800 s</small></article>
  <article><strong>0</strong><span>规范化回退</span><small>Raw 通过项零损失</small></article>
</section>
<section class="progression" aria-label="规范化能力增益">
  <h2>同源合成开发集的单调增益</h2>
  <div class="bar-row"><span>Raw / v2</span><i style="--p:66.39%"></i><b>478</b></div>
  <div class="bar-row"><span>对象层 v3</span><i style="--p:86.25%"></i><b>621</b></div>
  <div class="bar-row"><span>RTL / 空格 v4</span><i style="--p:96.39%"></i><b>694</b></div>
  <div class="bar-row"><span>公式语义 v5</span><i style="--p:98.19%"></i><b>707</b></div>
  <div class="bar-row"><span>修正源 v1.2</span><i style="--p:100%"></i><b>720</b></div>
  <p>每一级都保留旧通过项；v1.2 只修正错误的合成下划线几何，不改写 v1.1 官方结果。</p>
</section>
"""


STYLE = r"""
:root{color-scheme:light;--ink:#172033;--muted:#5c667d;--line:#dbe3ef;--paper:#fff;--wash:#f4f7fb;--blue:#2563eb;--green:#059669;--amber:#d97706}*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:linear-gradient(145deg,#eef5ff,#f8fafc 35%,#effcf7);color:var(--ink);font:15px/1.72 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}.shell{max-width:1500px;margin:auto;display:grid;grid-template-columns:280px minmax(0,1fr);gap:28px;padding:24px}.toc{position:sticky;top:18px;align-self:start;max-height:calc(100vh - 36px);overflow:auto;background:#ffffffdb;border:1px solid var(--line);border-radius:20px;padding:20px;box-shadow:0 16px 45px #31517b14;backdrop-filter:blur(12px)}.toc h2{font-size:15px;margin:0 0 12px}.toc a{display:block;color:#526078;text-decoration:none;padding:5px 8px;border-radius:8px}.toc a:hover{background:#e8f0ff;color:#1748a8}.toc .l3{padding-left:20px;font-size:13px}.document{min-width:0;background:var(--paper);border:1px solid var(--line);border-radius:24px;padding:clamp(22px,4vw,60px);box-shadow:0 20px 70px #31517b18}.document>h1{font-size:clamp(30px,4vw,52px);line-height:1.16;margin-top:0;letter-spacing:-.04em}.document h2{margin-top:2.2em;padding-top:.2em;border-top:1px solid var(--line);font-size:25px}.document h3{margin-top:1.8em;font-size:19px;color:#243a64}.document p,.document li{max-width:92ch}.document code{background:#edf2f8;border-radius:5px;padding:.1em .35em}.document pre{overflow:auto;background:#101827;color:#dbeafe;border-radius:14px;padding:16px}.document table{display:block;overflow:auto;border-collapse:collapse;margin:18px 0}.document th,.document td{border:1px solid var(--line);padding:9px 12px;text-align:left}.document th{background:#edf4ff}.document blockquote{margin:18px 0;border-left:4px solid var(--blue);background:#eff6ff;padding:10px 18px;color:#334155}.executive{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:26px 0}.executive article{border:1px solid var(--line);border-radius:16px;padding:17px;background:linear-gradient(150deg,#fff,#f5f9ff)}.executive strong{display:block;font-size:27px;color:#1748a8}.executive span,.executive small{display:block}.executive small{color:var(--muted);font-size:11px;margin-top:5px}.architecture{margin:26px 0;background:#f7faff;border:1px solid var(--line);border-radius:20px;padding:12px}.architecture svg{width:100%;height:auto}.architecture .node{fill:#fff;stroke:#b8c7dc;stroke-width:1.5;filter:url(#shadow)}.architecture .source{fill:#eef6ff;stroke:#60a5fa}.architecture .good{fill:#ecfdf5;stroke:#34d399}.architecture .warn{fill:#fff7ed;stroke:#fb923c}.architecture .output{fill:#eff6ff;stroke:#3b82f6}.architecture text{font-size:15px;font-weight:700;text-anchor:middle;fill:#172033}.architecture .sub{font-size:11px;font-weight:500;fill:#64748b}.architecture .edge{fill:none;stroke:#64748b;stroke-width:2;marker-end:url(#arrow)}.architecture .evidence{fill:#fff7ed;stroke:#fdba74}.architecture .evidence-title,.architecture .evidence-text{text-anchor:start}.architecture .evidence-title{font-size:15px;fill:#9a3412}.architecture .evidence-text{font-size:13px;font-weight:500;fill:#7c2d12}.architecture figcaption{color:var(--muted);font-size:13px;padding:4px 12px 8px}.progression{margin:24px 0;padding:20px;border:1px solid var(--line);border-radius:18px;background:#fbfdff}.progression h2{border:0;margin:0 0 16px;padding:0;font-size:19px}.bar-row{display:grid;grid-template-columns:140px minmax(120px,1fr) 48px;align-items:center;gap:10px;margin:8px 0}.bar-row i{height:14px;border-radius:999px;background:linear-gradient(90deg,#10b981 var(--p),#e6edf6 var(--p));box-shadow:inset 0 0 0 1px #ced9e8}.bar-row b{text-align:right}.progression p{color:var(--muted);font-size:12px}.stamp{display:inline-flex;gap:8px;align-items:center;color:#42526b;background:#edf2f8;border-radius:999px;padding:5px 10px;font-size:12px}@media(max-width:980px){.shell{grid-template-columns:1fr}.toc{position:relative;max-height:none}.executive{grid-template-columns:repeat(2,1fr)}}@media(max-width:600px){.shell{padding:8px}.document{border-radius:16px;padding:20px}.executive{grid-template-columns:1fr}.bar-row{grid-template-columns:105px 1fr 38px}.toc{display:none}}@media print{body{background:#fff}.shell{display:block;padding:0}.toc{display:none}.document{border:0;box-shadow:none;padding:0}.architecture{break-inside:avoid}}
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    source = args.source.resolve()
    output = args.output.resolve()
    prepared, headings = prepare_markdown(source.read_text(encoding="utf-8"))
    renderer = MarkdownIt("commonmark", {"html": True, "linkify": False})
    renderer.enable("table")
    body = renderer.render(prepared)
    title = headings[0][1] if headings else source.stem
    toc = "".join(
        f'<a class="l{level}" href="#{html.escape(slug, quote=True)}">'
        f'{html.escape(text)}</a>'
        for level, text, slug in headings[1:]
        if level <= 3
    )
    first_heading_end = body.find("</h1>")
    if first_heading_end >= 0:
        insertion = first_heading_end + len("</h1>")
        body = (
            body[:insertion]
            + '<p class="stamp">本地可运行 · 严格 Gold · 证据可追溯</p>'
            + dashboard_summary()
            + architecture_svg()
            + body[insertion:]
        )
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>{STYLE}</style></head>
<body><div class="shell"><nav class="toc" aria-label="目录"><h2>文档目录</h2>{toc}</nav><main class="document">{body}</main></div></body></html>
"""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8", newline="\n")
    print(f"rendered {output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
