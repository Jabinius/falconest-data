from __future__ import annotations

import argparse
import json
from html.parser import HTMLParser
from pathlib import Path


class StructureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: dict[str, int] = {}
        self.remote_references: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.tags[tag] = self.tags.get(tag, 0) + 1
        for name, value in attrs:
            if name in {"href", "src"} and value and value.startswith(
                ("http://", "https://", "//")
            ):
                self.remote_references.append(value)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("document", type=Path)
    args = parser.parse_args()
    document = args.document.resolve()
    value = document.read_text(encoding="utf-8", errors="strict")
    structure = StructureParser()
    structure.feed(value)
    structure.close()
    checks = {
        "doctype": value.casefold().startswith("<!doctype html>"),
        "utf8_meta": '<meta charset="utf-8">' in value.casefold(),
        "single_h1": structure.tags.get("h1", 0) == 1,
        "architecture_svg": structure.tags.get("svg", 0) == 1,
        "summary_cards": structure.tags.get("article", 0) == 4,
        "toc_present": 'class="toc"' in value,
        "responsive_viewport": 'name="viewport"' in value,
        "no_remote_references": not structure.remote_references,
        "no_replacement_character": "\ufffd" not in value,
    }
    report = {
        "document": str(document),
        "size_bytes": document.stat().st_size,
        "headings": sum(structure.tags.get(f"h{level}", 0) for level in range(1, 7)),
        "checks": checks,
        "remote_references": structure.remote_references,
        "passed": all(checks.values()),
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
