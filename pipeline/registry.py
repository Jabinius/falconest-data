from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from pipeline.util import FRAMEWORKS_ROOT, PROJECT_ROOT, read_json


REGISTRY_PATH = FRAMEWORKS_ROOT / "registry.json"


def load_registry() -> dict[str, Any]:
    registry = read_json(REGISTRY_PATH)
    if not isinstance(registry, dict) or not isinstance(registry.get("frameworks"), dict):
        raise ValueError(f"Invalid framework registry: {REGISTRY_PATH}")
    return registry


def validate_registry() -> list[dict[str, Any]]:
    """Validate every registered manifest and its project-relative resources."""

    errors: list[dict[str, Any]] = []
    registry = load_registry()
    for name, item in registry["frameworks"].items():
        versions = item.get("versions", {})
        if item.get("current") not in versions:
            errors.append({"framework": name, "error": "current version is not registered"})
        for version, entry in versions.items():
            manifest_value = entry.get("manifest")
            if not isinstance(manifest_value, str):
                errors.append({"framework": name, "version": version, "error": "manifest path missing"})
                continue
            manifest_path = PROJECT_ROOT / manifest_value
            if not manifest_path.is_file():
                errors.append({"framework": name, "version": version, "error": f"manifest missing: {manifest_value}"})
                continue
            try:
                manifest = read_json(manifest_path)
            except Exception as exc:
                errors.append({"framework": name, "version": version, "error": f"manifest unreadable: {exc}"})
                continue
            if manifest.get("framework") != name or str(manifest.get("version")) != str(version):
                errors.append({"framework": name, "version": version, "error": "manifest identity mismatch"})
            if not manifest.get("status"):
                errors.append({"framework": name, "version": version, "error": "manifest status missing"})
            for key in ("models", "artifacts"):
                for resource in manifest.get(key, []) or []:
                    if not isinstance(resource, dict) or not resource.get("path"):
                        continue
                    path_value = str(resource["path"])
                    if path_value.startswith(("/", "\\")):
                        continue
                    if not (PROJECT_ROOT / path_value).exists():
                        errors.append({"framework": name, "version": version, "error": f"resource missing: {path_value}"})
    return errors


def framework_entry(name: str, version: str | None = None) -> tuple[str, dict[str, Any]]:
    frameworks = load_registry()["frameworks"]
    if name not in frameworks:
        raise KeyError(f"Unknown framework: {name}")
    item = frameworks[name]
    selected = version or item["current"]
    if selected not in item["versions"]:
        raise KeyError(f"Unknown {name} version: {selected}")
    return selected, item["versions"][selected]


def load_adapter(
    name: str,
    version: str | None = None,
    *,
    execution_profile: str = "local",
):
    selected, entry = framework_entry(name, version)
    module_name, class_name = entry["adapter"].split(":", 1)
    adapter_class = getattr(importlib.import_module(module_name), class_name)
    manifest_path = PROJECT_ROOT / entry["manifest"]
    return adapter_class(
        version=selected,
        manifest_path=manifest_path,
        execution_profile=execution_profile,
    )


def set_current(name: str, version: str) -> None:
    registry = load_registry()
    item = registry["frameworks"].get(name)
    if not item or version not in item["versions"]:
        raise KeyError(f"Cannot promote unknown version: {name} {version}")
    item["current"] = version
    from pipeline.util import write_json

    write_json(REGISTRY_PATH, registry)
