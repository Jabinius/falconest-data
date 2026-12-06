"""System service boundary; implementation remains in the compatibility facade."""

from ..services import disk_snapshot, gpu_snapshot, upgrade_report

__all__ = ["disk_snapshot", "gpu_snapshot", "upgrade_report"]

