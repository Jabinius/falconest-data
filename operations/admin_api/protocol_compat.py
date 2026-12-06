from __future__ import annotations

from copy import deepcopy
from typing import Any

from pipeline.protocol import OUTPUT_PROTOCOL_VERSION, validate_manifest


LEGACY_ROLE_MAP = {"debug_archive": "debug"}
LEGACY_TYPE_MAP = {
    "text": "paragraph",
    "title": "heading",
    "equation": "formula",
    "interline_equation": "formula",
    "chart": "image",
    "page_footnote": "paragraph",
    "page_number": "paragraph",
    "header": "paragraph",
    "footer": "paragraph",
}


class UnsupportedOutputProtocol(ValueError):
    pass


def parse_result_manifest(
    value: dict[str, Any],
    expected_prefix: str | None = None,
) -> dict[str, Any]:
    """Return one stable read model without claiming legacy data is strict 3.0.1."""
    version = str(value.get("schema_version") or "")
    if version == OUTPUT_PROTOCOL_VERSION:
        if expected_prefix is None:
            structured = next(
                (
                    artifact
                    for artifact in value.get("artifacts", [])
                    if isinstance(artifact, dict)
                    and artifact.get("role") == "structured"
                ),
                None,
            )
            key = str(structured.get("key") or "") if structured else ""
            suffix = "/result/document.json"
            if not key.endswith(suffix):
                raise UnsupportedOutputProtocol(
                    "Cannot derive the strict attempt prefix from the manifest."
                )
            expected_prefix = key[: -len(suffix)]
        validate_manifest(value, expected_prefix)
        result = deepcopy(value)
        result["compatibility"] = {
            "mode": "strict",
            "source_protocol_version": OUTPUT_PROTOCOL_VERSION,
            "schema_valid": True,
            "warnings": [],
        }
        return result
    if version != "3.0":
        raise UnsupportedOutputProtocol(
            f"Unsupported result manifest schema_version: {version or '<missing>'}"
        )

    result = deepcopy(value)
    warnings = [
        "Legacy protocol 3.0 is displayed read-only and was not validated as 3.0.1."
    ]
    artifacts = result.get("artifacts")
    if not isinstance(artifacts, list):
        artifacts = []
        result["artifacts"] = artifacts
        warnings.append("Legacy manifest has no readable artifacts array.")
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        role = artifact.get("role")
        if role in LEGACY_ROLE_MAP:
            artifact["legacy_role"] = role
            artifact["role"] = LEGACY_ROLE_MAP[role]
        key = str(artifact.get("key") or "")
        if artifact.get("role") == "debug" and key.endswith("archive/debug.zip"):
            artifact["legacy_key"] = key

    entrypoints = result.get("entrypoints")
    if isinstance(entrypoints, dict) and "debug_archive" in entrypoints:
        entrypoints["debug"] = entrypoints.pop("debug_archive")
    result["compatibility"] = {
        "mode": "legacy-read-only",
        "source_protocol_version": "3.0",
        "schema_valid": False,
        "warnings": warnings,
    }
    return result


def parse_document(value: dict[str, Any]) -> dict[str, Any]:
    """Expose legacy pages as a flat read model while preserving source data."""
    version = str(value.get("schema_version") or "")
    blocks = value.get("blocks")
    if version == OUTPUT_PROTOCOL_VERSION and isinstance(blocks, list):
        result = deepcopy(value)
        result["compatibility"] = {
            "mode": "strict",
            "source_protocol_version": OUTPUT_PROTOCOL_VERSION,
        }
        return result

    pages = value.get("pages")
    if not isinstance(pages, list):
        raise UnsupportedOutputProtocol(
            "Document is neither an atomic 3.0.1 document nor a legacy pages document."
        )
    flattened: list[dict[str, Any]] = []
    for page_index, page in enumerate(pages, start=1):
        if not isinstance(page, dict):
            continue
        page_number = int(page.get("page_number") or page_index)
        page_blocks = page.get("blocks")
        if not isinstance(page_blocks, list):
            continue
        for legacy_block in page_blocks:
            if not isinstance(legacy_block, dict):
                continue
            block = deepcopy(legacy_block)
            raw_type = str(block.get("type") or "text").lower()
            block["type"] = LEGACY_TYPE_MAP.get(raw_type, raw_type)
            block["page"] = int(block.get("page") or page_number)
            block["reading_order"] = len(flattened)
            block.setdefault("id", f"legacy-p{page_number}-b{len(flattened) + 1}")
            confidence = block.get("confidence")
            if not isinstance(confidence, (int, float)) or isinstance(
                confidence, bool
            ):
                block["confidence"] = None
                block["confidence_source"] = "unavailable"
            else:
                block["confidence_source"] = block.get(
                    "confidence_source", "model"
                )
            if raw_type == "page_footnote":
                block["semantic_role"] = "footnote"
            provenance = block.get("provenance")
            if not isinstance(provenance, dict):
                provenance = {}
                block["provenance"] = provenance
            provenance.setdefault("raw_type", raw_type)
            flattened.append(block)
    return {
        **deepcopy(value),
        "blocks": flattened,
        "compatibility": {
            "mode": "legacy-read-only",
            "source_protocol_version": version or "1.0",
        },
    }
