"""Standard terminology for evaluation reference data.

The project historically used ``gold`` as an informal shorthand.  Public
evaluators such as OmniDocBench call the same object ``ground_truth``.  New
code should use the explicit names below; legacy reports are read through the
compatibility helpers and are never rewritten in place.
"""

from __future__ import annotations

from typing import Any


REFERENCE_KINDS = {
    "ground_truth",
    "human_verified_reference",
    "synthetic_reference",
    "source_derived_reference",
    "holdout_reference",
    "unavailable",
}


def reference_path(value: dict[str, Any]) -> str | None:
    """Return a reference file path while accepting legacy report keys."""

    for key in ("ground_truth_path", "reference_path", "gold_path"):
        candidate = value.get(key)
        if candidate:
            return str(candidate)
    for key in ("ground_truth", "reference"):
        direct = value.get(key)
        if isinstance(direct, str) and direct:
            return direct
        if isinstance(direct, dict):
            # OmniDocBench-shaped reports commonly store the annotation as
            # ``ground_truth: {path: ...}``, while evaluator configs use
            # ``data_path``.  Only inspect these keys on an explicitly named
            # reference object; never treat an arbitrary prediction path as
            # ground truth.
            for nested_key in ("path", "data_path", "ground_truth_path", "reference_path"):
                candidate = direct.get(nested_key)
                if candidate:
                    return str(candidate)
    for key in ("ground_truth", "reference", "benchmark", "dataset", "evaluation"):
        nested = value.get(key)
        if isinstance(nested, dict):
            path = reference_path(nested)
            if path:
                return path
    return None


def reference_available(value: dict[str, Any]) -> bool:
    """Return whether a report contains a usable reference annotation path."""

    return reference_path(value) is not None


def reference_assessment(value: dict[str, Any]) -> dict[str, Any]:
    """Describe whether a reference is suitable for an accuracy comparison.

    A PDF-derived draft is useful for source-consistency diagnostics, but it
    is not an authoritative semantic ground truth.  In particular, the local
    linear-algebra source draft is explicitly excluded until independently
    reviewed.
    """

    path = reference_path(value)
    if not path:
        return {
            "available": False,
            "authoritative": False,
            "reason": "missing_reference_path",
        }
    record: dict[str, Any] = value
    for key in ("ground_truth", "reference"):
        nested = value.get(key)
        if isinstance(nested, dict):
            record = nested
            break
    status = str(record.get("status") or "").upper()
    if "linear-algebra-strang-5e-source-ground-truth" in path.lower():
        reason = "textbook_source_derived_reference"
    elif record.get("semantic_gold") is False:
        reason = "not_semantic_ground_truth"
    elif "DRAFT" in status or "NEEDS_REVIEW" in status:
        reason = "reference_not_final"
    else:
        return {"available": True, "authoritative": True, "reason": None}
    return {"available": True, "authoritative": False, "reason": reason}


def normalize_reference_fields(value: dict[str, Any]) -> dict[str, Any]:
    """Expose explicit reference fields without changing historical evidence."""

    result = dict(value)
    path = reference_path(value)
    if path is not None:
        result["ground_truth_path"] = path
    if "reference_kind" not in result:
        result["reference_kind"] = (
            "ground_truth" if path is not None else "unavailable"
        )
    assessment = reference_assessment(value)
    result["reference_authoritative"] = assessment["authoritative"]
    result["reference_exclusion_reason"] = assessment["reason"]
    return result
