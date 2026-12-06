from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _load_exporter():
    path = ROOT / "scripts/export_degradation_prediction_from_run.py"
    spec = importlib.util.spec_from_file_location("export_degradation_prediction_from_run", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_table_markdown_is_not_replaced_by_derived_natural_language() -> None:
    exporter = _load_exporter()
    table_markdown = "| A | B |\n| --- | --- |\n| 1 | 2 |"
    block = {
        "type": "table",
        "table": {"markdown": table_markdown},
        "natural_language": {"text": "表格，共2行、2列。"},
    }
    assert exporter._block_markdown(block) == table_markdown
