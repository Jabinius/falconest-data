import json
from pathlib import Path

from pipeline.renormalize import normalization_inputs


def test_resilient_paddle_run_uses_scan_specialist_outputs(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    paddle = raw / "paddle-scan-specialist"
    paddle.mkdir(parents=True)
    (raw / "conversion-route.json").write_text(
        json.dumps({"selected": "paddleocr-vl"}), encoding="utf-8"
    )
    structured = paddle / "_falconest_paddle_pages.json"
    markdown = paddle / "_falconest_paddle_pages.md"
    structured.write_text("{}", encoding="utf-8")
    markdown.write_text("text", encoding="utf-8")
    selected_structured, selected_markdown = normalization_inputs(
        {"framework": "resilient-local-pdf"}, raw
    )
    assert selected_structured == structured
    assert selected_markdown == markdown
