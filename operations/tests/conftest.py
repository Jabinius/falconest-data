"""Compatibility import map for the pre-refactor ``scripts`` namespace."""

from __future__ import annotations

import sys
from pathlib import Path

import operations.tools as _operations_tools


# Keep historical tests and third-party experiments importable while the
# physical implementation lives below operations/tools and benchmarks/tools.
_operations_tools.__path__ = [
    str(Path(__file__).resolve().parents[1] / "tools"),
    str(Path(__file__).resolve().parents[2] / "benchmarks" / "tools"),
]
sys.modules.setdefault("scripts", _operations_tools)
