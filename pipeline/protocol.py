from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from pipeline.util import PROJECT_ROOT


OUTPUT_PROTOCOL_VERSION = "3.0.1"
PROTOCOL_ROOT = (
    PROJECT_ROOT / "worker" / "protocols" / "document-processing" / OUTPUT_PROTOCOL_VERSION
)
DOCUMENT_SCHEMA_PATH = PROTOCOL_ROOT / "document.schema.json"
MANIFEST_SCHEMA_PATH = PROTOCOL_ROOT / "result-manifest.schema.json"
RELEASE_PATH = PROTOCOL_ROOT / "release.json"
EXPECTED_ARTIFACT_ROLES = {
    "structured",
    "markdown",
    "plain_text",
    "preview_html",
    "validation",
    "debug",
}
EXPECTED_ENTRYPOINT_ROLES = EXPECTED_ARTIFACT_ROLES - {"debug"}
REMOTE_REFERENCE = re.compile(
    r"""(?:src|href)=["'](?!data:|#)(?:https?:)?//""", re.I
)


class ProtocolValidationError(ValueError):
    pass


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ProtocolValidationError(f"Protocol JSON must be an object: {path}")
    return value


def verify_protocol_cache() -> dict[str, Any]:
    release = _read_json(RELEASE_PATH)
    if release.get("version") != OUTPUT_PROTOCOL_VERSION:
        raise ProtocolValidationError("Local protocol release version mismatch.")
    results: dict[str, bool] = {}
    for name, metadata in release.get("files", {}).items():
        if not isinstance(metadata, dict):
            raise ProtocolValidationError(f"Invalid release entry: {name}")
        path = PROTOCOL_ROOT / name
        if not path.is_file():
            raise ProtocolValidationError(f"Protocol file is missing: {path}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        expected = str(metadata.get("sha256", ""))
        if digest != expected:
            raise ProtocolValidationError(
                f"Protocol hash mismatch for {name}: expected={expected}, actual={digest}"
            )
        results[name] = True
    return {
        "version": OUTPUT_PROTOCOL_VERSION,
        "root": str(PROTOCOL_ROOT),
        "files": results,
    }


def _validate(schema_path: Path, value: dict[str, Any], label: str) -> None:
    schema = _read_json(schema_path)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(value), key=lambda item: list(item.absolute_path))
    if errors:
        details = []
        for error in errors[:20]:
            path = "/".join(str(item) for item in error.absolute_path) or "$"
            details.append(f"{path}: {error.message}")
        raise ProtocolValidationError(f"{label} schema validation failed: " + "; ".join(details))


def validate_document(document: dict[str, Any]) -> None:
    _validate(DOCUMENT_SCHEMA_PATH, document, "Document")
    blocks = document["blocks"]
    ids = [str(block["id"]) for block in blocks]
    if len(ids) != len(set(ids)):
        raise ProtocolValidationError("Document block IDs are not unique.")
    orders = [int(block["reading_order"]) for block in blocks]
    if orders != list(range(len(blocks))):
        raise ProtocolValidationError("Document reading_order must be globally consecutive.")
    for block in blocks:
        repairs = block.get("formula_repairs")
        if repairs is not None and (
            block.get("type") != "formula"
            or not isinstance(repairs, list)
            or not repairs
            or not all(
                isinstance(item, str) and item.strip() for item in repairs
            )
            or not isinstance(block.get("latex_source"), str)
        ):
            raise ProtocolValidationError(
                f"Block {block['id']} formula repair metadata is invalid."
            )
        inline_formulas = block.get("inline_formulas")
        if inline_formulas is not None and (
            not isinstance(inline_formulas, list)
            or not all(
                isinstance(item, str) and item.strip()
                for item in inline_formulas
            )
        ):
            raise ProtocolValidationError(
                f"Block {block['id']} inline_formulas must be non-empty strings."
            )
        narration = block.get("natural_language")
        if narration is None:
            continue
        if not isinstance(narration, dict):
            raise ProtocolValidationError(
                f"Block {block['id']} natural_language must be an object."
            )
        if not isinstance(narration.get("text"), str):
            raise ProtocolValidationError(
                f"Block {block['id']} natural_language.text must be a string."
            )
        if narration.get("source") not in {
            "extracted",
            "derived",
            "model",
            "caption",
            "unavailable",
        }:
            raise ProtocolValidationError(
                f"Block {block['id']} natural_language.source is invalid."
            )
        for name in ("complete", "requires_review"):
            if not isinstance(narration.get(name), bool):
                raise ProtocolValidationError(
                    f"Block {block['id']} natural_language.{name} must be boolean."
                )


def validate_html(document: dict[str, Any], html_value: str) -> None:
    if REMOTE_REFERENCE.search(html_value):
        raise ProtocolValidationError("HTML contains a remote src or href.")
    for block in document["blocks"]:
        block_id = str(block["id"])
        if html_value.count(f'data-block-id="{block_id}"') != 1:
            raise ProtocolValidationError(
                f"HTML must contain exactly one node for block {block_id}."
            )
        if block["type"] == "image":
            asset_ref = str(block["image"]["asset_ref"])
            if html_value.count(f'data-asset-ref="{asset_ref}"') != 1:
                raise ProtocolValidationError(
                    f"HTML image asset_ref mismatch: {asset_ref}"
                )
        if block["type"] == "formula" and (
            'annotation encoding="application/x-tex"' not in html_value
        ):
            raise ProtocolValidationError("HTML formula annotation is missing.")


def validate_manifest(manifest: dict[str, Any], expected_prefix: str) -> None:
    _validate(MANIFEST_SCHEMA_PATH, manifest, "Manifest")
    artifacts = manifest["artifacts"]
    roles = [str(item["role"]) for item in artifacts]
    if set(roles) != EXPECTED_ARTIFACT_ROLES or len(roles) != len(set(roles)):
        raise ProtocolValidationError("Manifest artifact roles are incomplete or duplicated.")
    by_role = {str(item["role"]): item for item in artifacts}
    if set(manifest["entrypoints"]) != EXPECTED_ENTRYPOINT_ROLES:
        raise ProtocolValidationError("Manifest entrypoint roles are invalid.")
    for role, key in manifest["entrypoints"].items():
        if key != by_role[role]["key"]:
            raise ProtocolValidationError(f"Entrypoint does not match artifact role: {role}")
    normalized_prefix = expected_prefix.rstrip("/") + "/"
    for item in artifacts:
        key = str(item["key"])
        if not key.startswith(normalized_prefix) or ".." in key.split("/"):
            raise ProtocolValidationError(f"Artifact key escapes attempt prefix: {key}")
