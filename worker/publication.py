from __future__ import annotations

import base64
import html
import json
import mimetypes
import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote


STYLESHEET = re.compile(
    r"""<link(?=[^>]*\brel=["']stylesheet["'])[^>]*\bhref=["']([^"']+)["'][^>]*>""",
    re.I,
)
SCRIPT = re.compile(
    r"""<script[^>]*\bsrc=["']([^"']+)["'][^>]*>\s*</script>""",
    re.I,
)
IMAGE_SOURCE = re.compile(
    r"""(<(?:img|source)\b[^>]*\bsrc=["'])([^"']+)(["'])""",
    re.I,
)
CSS_URL = re.compile(r"""url\(\s*(['"]?)([^)'"]+)\1\s*\)""", re.I)
HTML_TAG = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class PublicationArtifact:
    role: str
    name: str
    media_type: str
    path: Path
    oss_relative_key: str


def _local_resource(root: Path, reference: str, *, base: Path | None = None) -> Path | None:
    value = unquote(reference.split("#", 1)[0].split("?", 1)[0]).strip()
    if not value or value.startswith(("data:", "http://", "https://", "//", "#")):
        return None
    candidate = ((base or root) / value).resolve()
    resolved_root = root.resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def _data_uri(path: Path) -> str:
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{media_type};base64,{encoded}"


def _inline_css(run_dir: Path, css_path: Path) -> str:
    value = css_path.read_text(encoding="utf-8", errors="replace")

    def replace_url(match: re.Match[str]) -> str:
        reference = match.group(2)
        resource = _local_resource(run_dir, reference, base=css_path.parent)
        return f"url({_data_uri(resource)})" if resource else match.group(0)

    return CSS_URL.sub(replace_url, value)


def self_contained_html(run_dir: Path) -> str:
    source = run_dir / "document.html"
    value = source.read_text(encoding="utf-8", errors="replace")

    def replace_stylesheet(match: re.Match[str]) -> str:
        resource = _local_resource(run_dir, match.group(1))
        if not resource:
            return match.group(0)
        return f"<style data-falconest-inline-source=\"{html.escape(match.group(1))}\">\n{_inline_css(run_dir, resource)}\n</style>"

    def replace_script(match: re.Match[str]) -> str:
        resource = _local_resource(run_dir, match.group(1))
        if not resource:
            return match.group(0)
        script = resource.read_text(encoding="utf-8", errors="replace")
        return f"<script data-falconest-inline-source=\"{html.escape(match.group(1))}\">\n{script}\n</script>"

    def replace_image(match: re.Match[str]) -> str:
        resource = _local_resource(run_dir, match.group(2))
        if not resource:
            return match.group(0)
        return f"{match.group(1)}{_data_uri(resource)}{match.group(3)}"

    value = STYLESHEET.sub(replace_stylesheet, value)
    value = SCRIPT.sub(replace_script, value)
    value = IMAGE_SOURCE.sub(replace_image, value)
    marker = '<meta name="falconest-output-schema" content="3.0.1">'
    if 'name="falconest-output-schema"' not in value:
        value = value.replace("<head>", f"<head>\n  {marker}", 1)
    return value


def document_plain_text(document: dict[str, object], markdown: str) -> str:
    values: list[str] = []
    pages = document.get("pages")
    if isinstance(pages, list):
        for page in pages:
            if not isinstance(page, dict):
                continue
            blocks = page.get("blocks")
            if not isinstance(blocks, list):
                continue
            ordered = sorted(
                (block for block in blocks if isinstance(block, dict)),
                key=lambda block: int(block.get("reading_order", 0)),
            )
            for block in ordered:
                candidate = block.get("text")
                if not isinstance(candidate, str) or not candidate.strip():
                    candidate = block.get("latex")
                if not isinstance(candidate, str) or not candidate.strip():
                    candidate = block.get("html")
                    if isinstance(candidate, str):
                        candidate = html.unescape(HTML_TAG.sub(" ", candidate))
                if isinstance(candidate, str):
                    text = re.sub(r"[ \t]+", " ", candidate).strip()
                    if text and (not values or values[-1] != text):
                        values.append(text)
    if values:
        return "\n\n".join(values).rstrip() + "\n"
    fallback = re.sub(r"!\[[^\]]*]\([^)]+\)", "", markdown)
    fallback = re.sub(r"(?m)^#{1,6}\s+", "", fallback)
    fallback = re.sub(r"(?m)^\s*[-*+]\s+", "", fallback)
    return fallback.strip() + "\n"


def _debug_archive(run_dir: Path, target: Path) -> None:
    include_roots = ("raw", "logs", "validation")
    with zipfile.ZipFile(
        target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        run_metadata = run_dir / "run.json"
        if run_metadata.is_file():
            archive.write(run_metadata, "run.json")
        # DOCX is an optional rich-text projection in the stable 3.0.1
        # protocol.  Keep it in the fixed debug bundle until the protocol
        # gains a dedicated entrypoint, so remote publication remains
        # backward-compatible while the artifact is still downloadable.
        docx_path = run_dir / "document.docx"
        if docx_path.is_file():
            archive.write(docx_path, "document.docx")
        for name in include_roots:
            root = run_dir / name
            if not root.is_dir():
                continue
            for path in sorted(item for item in root.rglob("*") if item.is_file()):
                archive.write(path, path.relative_to(run_dir).as_posix())


def build_publication(run_dir: Path, output_dir: Path) -> list[PublicationArtifact]:
    output_dir.mkdir(parents=True, exist_ok=True)
    document_json_path = run_dir / "document.json"
    markdown_path = run_dir / "document.md"
    plain_text_path = run_dir / "document.txt"
    validation_path = run_dir / "validation" / "report.json"
    required = (
        document_json_path,
        markdown_path,
        plain_text_path,
        run_dir / "document.html",
        validation_path,
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Publication inputs are missing: " + ", ".join(missing))

    structured_target = output_dir / "document.json"
    markdown_target = output_dir / "document.md"
    text_target = output_dir / "document.txt"
    html_target = output_dir / "document.html"
    validation_target = output_dir / "validation.json"
    archive_target = output_dir / "debug.zip"

    shutil.copy2(document_json_path, structured_target)
    shutil.copy2(markdown_path, markdown_target)
    shutil.copy2(plain_text_path, text_target)
    html_target.write_text(
        self_contained_html(run_dir), encoding="utf-8", newline="\n"
    )
    shutil.copy2(validation_path, validation_target)
    _debug_archive(run_dir, archive_target)

    return [
        PublicationArtifact(
            "structured",
            "document.json",
            "application/json",
            structured_target,
            "result/document.json",
        ),
        PublicationArtifact(
            "markdown",
            "document.md",
            "text/markdown; charset=utf-8",
            markdown_target,
            "result/document.md",
        ),
        PublicationArtifact(
            "plain_text",
            "document.txt",
            "text/plain; charset=utf-8",
            text_target,
            "result/document.txt",
        ),
        PublicationArtifact(
            "preview_html",
            "document.html",
            "text/html; charset=utf-8",
            html_target,
            "result/document.html",
        ),
        PublicationArtifact(
            "validation",
            "validation.json",
            "application/json",
            validation_target,
            "result/validation.json",
        ),
        PublicationArtifact(
            "debug",
            "debug.zip",
            "application/zip",
            archive_target,
            "debug.zip",
        ),
    ]
