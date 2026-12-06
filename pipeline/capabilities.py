"""Single source of truth for document-processing execution profiles.

The website and the Worker must agree on the *same* immutable profile id.  A
profile is the Cartesian product of a registered framework, an exact version,
and one of the modes declared by that version's manifest.  This module keeps
the projection used by the Worker capabilities heartbeat and by the website
catalog in one place; it deliberately does not promote candidate versions.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable

from pipeline.registry import load_adapter, load_registry
from pipeline.util import PROJECT_ROOT, read_json


PROFILE_SCHEMA_VERSION = "1.0"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = read_json(path)
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def make_profile_id(framework: str, version: str, mode: str) -> str:
    """Return the stable id used by protocol 2.0/3.0.1 jobs."""

    values = (str(framework).strip(), str(version).strip(), str(mode).strip())
    if not all(values) or any(" " in value for value in values):
        raise ValueError(f"Invalid execution profile components: {values!r}")
    return "-".join(values)


def split_profile_id(value: str) -> tuple[str, str, str]:
    """Split a profile id using the registry, handling hyphenated names."""

    registry = load_registry().get("frameworks", {})
    raw = str(value).strip()
    for framework, entry in registry.items():
        prefix = f"{framework}-"
        if not raw.startswith(prefix):
            continue
        remainder = raw[len(prefix) :]
        for version in entry.get("versions", {}):
            version_prefix = f"{version}-"
            if remainder.startswith(version_prefix):
                mode = remainder[len(version_prefix) :]
                if mode:
                    return framework, str(version), mode
    raise ValueError(f"Unknown execution profile id: {value!r}")


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tier(status: str, *, mode: str, framework: str) -> tuple[str, str]:
    normalized = status.lower()
    if normalized == "stable":
        quality = "highest" if mode in {"hybrid-high", "vlm-engine", "standard-accurate"} else "standard"
    elif normalized.startswith("candidate"):
        quality = "candidate"
    elif normalized.startswith("experimental") or normalized.startswith("development"):
        quality = "experimental"
    else:
        quality = "unavailable"

    if "fast" in mode or mode.endswith("-cpu") or framework in {"rapidocr", "native-pdf-object"}:
        speed = "fast"
    elif "high" in mode or "accurate" in mode or "vlm" in mode:
        speed = "slow"
    else:
        speed = "balanced"
    return quality, speed


def _features(framework: str, mode: str, outputs: Iterable[str]) -> list[str]:
    value = f"{framework} {mode}".lower()
    output_set = {str(item).lower() for item in outputs}
    features: list[str] = []
    def add(name: str) -> None:
        if name not in features:
            features.append(name)

    if any(token in value for token in ("ocr", "mineru", "paddle", "rapid")):
        add("ocr")
    if any(token in value for token in ("formula", "mineru", "paddle", "docling", "hybrid")):
        add("formula")
    if any(token in value for token in ("table", "docling", "mineru", "paddle")):
        add("table")
    if any(token in value for token in ("image", "vlm", "mineru", "hybrid")):
        add("image-analysis")
    if "layout" in value or "docling" in value or "mineru" in value:
        add("layout")
    if "facsimile" in output_set or "native" in value:
        add("native-text-fallback")
    return features


def _model_summary(manifest: dict[str, Any], manifest_path: Path) -> tuple[list[dict[str, Any]], str | None]:
    models = manifest.get("models")
    summary: list[dict[str, Any]] = []
    for model in models if isinstance(models, list) else []:
        if not isinstance(model, dict):
            continue
        summary.append(
            {
                key: model[key]
                for key in ("name", "revision", "path")
                if model.get(key) is not None
            }
        )
    integrity = manifest.get("model_integrity")
    integrity_path: Path | None = None
    if isinstance(integrity, dict) and integrity.get("path"):
        integrity_path = PROJECT_ROOT / str(integrity["path"])
    integrity_sha = _sha256(integrity_path) if integrity_path else None
    return summary, integrity_sha


def profile_from_manifest(
    framework: str,
    version: str,
    manifest: dict[str, Any],
    mode: str,
    *,
    doctor: dict[str, Any] | None = None,
    execution_profile: str = "local",
) -> dict[str, Any]:
    """Build a JSON-safe profile projection from a locked manifest."""

    status = str(manifest.get("status", "unknown"))
    inputs = [str(item) for item in manifest.get("inputs", []) or []]
    outputs = [str(item) for item in manifest.get("outputs", []) or []]
    quality_tier, speed_tier = _tier(status, mode=mode, framework=framework)
    models, integrity_sha = _model_summary(manifest, PROJECT_ROOT / "missing")
    manifest_path = PROJECT_ROOT / str(manifest.get("_manifest_path", ""))
    manifest_sha = _sha256(manifest_path)
    if manifest_sha is None and manifest.get("_manifest_bytes_sha256"):
        manifest_sha = str(manifest["_manifest_bytes_sha256"])

    offline = manifest.get("offline") is True and execution_profile == "local"
    profile_id = make_profile_id(framework, version, mode)
    result: dict[str, Any] = {
        "profile_id": profile_id,
        "display_name": f"{framework} {version} · {mode}",
        "framework": framework,
        "framework_version": version,
        "mode": mode,
        "status": status,
        "published": status == "stable",
        "quality_tier": quality_tier,
        "speed_tier": speed_tier,
        "features": _features(framework, mode, outputs),
        "input_types": inputs,
        "output_types": outputs,
        "availability": "UNKNOWN",
        "ready": False,
        "offline": offline,
        "execution_profile": execution_profile,
        "output_protocol_versions": ["3.0.1"],
        "options_schema": manifest.get(
            "options_schema",
            {"type": "object", "additionalProperties": False, "properties": {}},
        ),
        "default_options": manifest.get("default_options", {}),
        "hardware_requirements": manifest.get("hardware", {}),
        "limits": manifest.get("limits", {}),
        "models": models,
        "model_integrity_sha256": integrity_sha,
        "manifest_sha256": manifest_sha,
        "manifest_path": manifest.get("_manifest_path"),
    }
    if doctor is not None:
        result["doctor"] = doctor
        result["ready"] = bool(doctor.get("ok")) and offline
        result["availability"] = "AVAILABLE" if result["ready"] else "UNAVAILABLE"
        result["model_integrity_ok"] = bool(integrity_sha) if manifest.get("model_integrity") else True
        if result["model_integrity_ok"] is False:
            result["ready"] = False
            result["availability"] = "UNAVAILABLE"
    return result


def registry_profiles(*, execution_profile: str = "local") -> list[dict[str, Any]]:
    """Enumerate every declared profile without running a doctor check."""

    result: list[dict[str, Any]] = []
    registry = load_registry().get("frameworks", {})
    for framework, framework_entry in registry.items():
        for version, version_entry in framework_entry.get("versions", {}).items():
            manifest_path = PROJECT_ROOT / str(version_entry.get("manifest", ""))
            manifest = _read_json(manifest_path)
            if not isinstance(manifest, dict):
                continue
            manifest = dict(manifest)
            manifest["_manifest_path"] = str(manifest_path.relative_to(PROJECT_ROOT)).replace("\\", "/")
            for mode in manifest.get("modes", []) or []:
                result.append(profile_from_manifest(framework, str(version), manifest, str(mode), execution_profile=execution_profile))
    return result


def worker_profiles(
    configured_profile_ids: Iterable[str], *, execution_profile: str = "local"
) -> dict[str, dict[str, Any]]:
    """Resolve configured profiles and run each adapter doctor once per version."""

    requested = {str(value) for value in configured_profile_ids if str(value).strip()}
    profiles = {item["profile_id"]: item for item in registry_profiles(execution_profile=execution_profile)}
    doctors: dict[tuple[str, str], dict[str, Any]] = {}
    for profile_id in sorted(requested):
        item = profiles.get(profile_id)
        if item is None:
            profiles[profile_id] = {
                "profile_id": profile_id,
                "ready": False,
                "availability": "UNAVAILABLE",
                "error": "Profile is not present in the local registry.",
                "output_protocol_versions": ["3.0.1"],
            }
            continue
        key = (str(item["framework"]), str(item["framework_version"]))
        if key not in doctors:
            try:
                adapter = load_adapter(*key, execution_profile=execution_profile)
                doctors[key] = adapter.doctor()
            except Exception as exc:
                doctors[key] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        manifest_path = PROJECT_ROOT / str(
            item.get(
                "manifest_path",
                f"pipeline/frameworks/{item['framework']}/versions/"
                f"{item['framework_version']}/manifest.json",
            )
        )
        manifest = _read_json(manifest_path)
        if isinstance(manifest, dict):
            manifest = dict(manifest)
            manifest["_manifest_path"] = str(manifest_path.relative_to(PROJECT_ROOT)).replace("\\", "/")
            profiles[profile_id] = profile_from_manifest(
                str(item["framework"]), str(item["framework_version"]), manifest, str(item["mode"]),
                doctor=doctors[key], execution_profile=execution_profile,
            )
    return {key: profiles[key] for key in sorted(requested)}
