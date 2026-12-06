from __future__ import annotations

import html
import re
import shutil
from pathlib import Path

from markdown_it import MarkdownIt

from pipeline.util import PROJECT_ROOT


BLOCK_MATH = re.compile(r"(?ms)^\s*\$\$\s*\n?(.*?)\n?\s*\$\$\s*$")
INLINE_MATH = re.compile(r"(?<!\\)\$(?!\$)(.+?)(?<!\\)\$")
SLASH_BLOCK_MATH = re.compile(r"(?s)\\\[(.*?)\\\]")
SLASH_INLINE_MATH = re.compile(r"(?s)\\\((.*?)\\\)")


def _protect_math(markdown: str) -> tuple[str, dict[str, str]]:
    replacements: dict[str, str] = {}

    def block(match: re.Match[str]) -> str:
        token = f"MATH_BLOCK_{len(replacements):08d}"
        marker = f'<div data-math-token="{token}"></div>'
        latex = html.escape(match.group(1).strip(), quote=False)
        replacements[marker] = (
            f'<div class="math-block" data-latex="{html.escape(match.group(1).strip(), quote=True)}">'
            f"\\[{latex}\\]</div>"
        )
        return f"\n{marker}\n"

    protected = SLASH_BLOCK_MATH.sub(block, markdown)
    protected = BLOCK_MATH.sub(block, protected)

    def inline(match: re.Match[str]) -> str:
        token = f"MATH_INLINE_{len(replacements):08d}"
        marker = f'<span data-math-token="{token}"></span>'
        latex = html.escape(match.group(1).strip(), quote=False)
        replacements[marker] = (
            f'<span class="math-inline" data-latex="{html.escape(match.group(1).strip(), quote=True)}">'
            f"\\({latex}\\)</span>"
        )
        return marker

    protected = SLASH_INLINE_MATH.sub(inline, protected)
    return INLINE_MATH.sub(inline, protected), replacements


def _copy_katex_assets(output_assets: Path) -> bool:
    source = PROJECT_ROOT / "pipeline" / "export" / "vendor" / "katex"
    if not (source / "katex.min.js").is_file():
        return False
    target = output_assets / "vendor" / "katex"
    shutil.copytree(source, target, dirs_exist_ok=True)
    return True


def render_offline_html(markdown_path: Path, output_path: Path, assets_dir: Path) -> None:
    markdown = markdown_path.read_text(encoding="utf-8", errors="replace")
    protected, replacements = _protect_math(markdown)
    body = MarkdownIt("commonmark", {"html": True}).render(protected)
    for marker, replacement in replacements.items():
        body = body.replace(marker, replacement)
    katex_ready = _copy_katex_assets(assets_dir)
    relative_assets = Path(assets_dir.name) / "vendor" / "katex"
    if katex_ready:
        math_assets = f"""
  <link rel="stylesheet" href="{relative_assets.as_posix()}/katex.min.css">
  <script defer src="{relative_assets.as_posix()}/katex.min.js"></script>
  <script defer src="{relative_assets.as_posix()}/contrib/auto-render.min.js"></script>
  <script>
    document.addEventListener("DOMContentLoaded", function() {{
      const nativeSetAttribute = Element.prototype.setAttribute;
      Element.prototype.setAttribute = function(name, value) {{
        const invalidEmptyMathMLSpacing =
          this.namespaceURI === "http://www.w3.org/1998/Math/MathML" &&
          String(name).toLowerCase() === "columnspacing" &&
          String(value).trim() === "";
        if (!invalidEmptyMathMLSpacing) nativeSetAttribute.call(this, name, value);
      }};
      try {{
        renderMathInElement(document.body, {{
          delimiters: [
            {{left: "\\\\[", right: "\\\\]", display: true}},
            {{left: "\\\\(", right: "\\\\)", display: false}}
          ],
          throwOnError: false,
          errorColor: "#b91c1c",
          strict: "warn"
        }});
      }} finally {{
        Element.prototype.setAttribute = nativeSetAttribute;
      }}
    }});
  </script>"""
    else:
        math_assets = """
  <!-- KaTeX assets are missing. LaTeX source remains visible and is reported by validation. -->"""
    title = html.escape(markdown_path.stem)
    output_path.write_text(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{title}</title>{math_assets}
  <style>
    body {{ max-width: 980px; margin: auto; padding: 36px 28px 80px; font: 17px/1.65 Georgia,serif; }}
    img {{ max-width: 100%; height: auto; display: block; margin: 1em auto; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th,td {{ border: 1px solid #aaa; padding: .35em .55em; vertical-align: top; }}
    pre {{ overflow-x: auto; padding: 1em; background: #f4f4f4; }}
    .math-block {{ overflow-x: auto; text-align: center; }}
    .katex-error {{ color: #b91c1c; }}
  </style>
</head>
<body>
{body}
</body>
</html>
""",
        encoding="utf-8",
    )
