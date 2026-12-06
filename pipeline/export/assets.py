from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from urllib.parse import unquote


MARKDOWN_IMAGE = re.compile(r"(!\[[^\]]*]\()([^)]+)(\))")
HTML_RESOURCE = re.compile(r"((?:src|href)=[\"'])([^\"']+)([\"'])", re.I)


def materialize_markdown_assets(
    source_markdown: Path,
    target_markdown: Path,
    raw_root: Path,
    assets_dir: Path,
) -> None:
    text = source_markdown.read_text(encoding="utf-8", errors="replace")
    raw_root = raw_root.resolve()
    content_root = assets_dir / "content"

    def rewrite(match: re.Match[str]) -> str:
        original = match.group(2).strip()
        value = original.split(maxsplit=1)[0].strip("<>")
        if value.startswith(("http://", "https://", "data:", "#")):
            return match.group(0)
        source = (source_markdown.parent / unquote(value)).resolve()
        if not source.is_file() or raw_root not in source.parents:
            return match.group(0)
        relative = source.relative_to(raw_root)
        relative_hash = hashlib.sha256(
            relative.as_posix().encode("utf-8")
        ).hexdigest()[:12]
        destination = content_root / f"{relative_hash}-{source.name}"
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        public_path = (Path("assets") / "content" / destination.name).as_posix()
        return f"{match.group(1)}{public_path}{match.group(3)}"

    text = MARKDOWN_IMAGE.sub(rewrite, text)
    text = HTML_RESOURCE.sub(rewrite, text)
    target_markdown.write_text(text, encoding="utf-8", newline="\n")
