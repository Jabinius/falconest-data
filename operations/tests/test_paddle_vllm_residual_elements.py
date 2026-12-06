from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_paddle_vllm_residual_elements.py"
SPEC = importlib.util.spec_from_file_location("paddle_residual_elements", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def test_request_body_is_deterministic_and_uses_data_url() -> None:
    value = MODULE.request_body(b"png", "Chart Recognition:")
    assert value["model"] == "PaddlePaddle/PaddleOCR-VL-1.6"
    assert value["temperature"] == 0
    content = value["messages"][0]["content"]
    assert content[0]["image_url"]["url"] == "data:image/png;base64,cG5n"
    assert content[1]["text"] == "Chart Recognition:"
