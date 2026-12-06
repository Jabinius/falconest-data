"""Run service boundary; implementation remains in the compatibility facade."""

from ..services import LocalJobRunner, historic_runs, validation_summary_for

__all__ = ["LocalJobRunner", "historic_runs", "validation_summary_for"]

