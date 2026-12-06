from __future__ import annotations

import shutil
from pathlib import Path


def prefer_native_pdftoppm(discovered: Path) -> Path:
    """Resolve Codex's Windows shim to the bundled native executable when present."""
    if discovered.suffix.casefold() not in {".cmd", ".bat"}:
        return discovered
    try:
        dependencies = discovered.resolve().parents[2]
    except IndexError:
        return discovered
    native = dependencies / "native/poppler/Library/bin/pdftoppm.exe"
    return native if native.is_file() else discovered


def default_pdftoppm() -> Path | None:
    discovered = shutil.which("pdftoppm")
    return prefer_native_pdftoppm(Path(discovered)) if discovered else None
