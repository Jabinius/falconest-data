from __future__ import annotations

import hashlib
import json
from pathlib import Path

from scripts.render_region_gold_review import build_payload, render


ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = ROOT / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json"


def test_image_semantics_candidates_are_diverse_label_blind_and_non_scoreable() -> None:
    candidate = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    assert candidate["item_count"] == 20
    assert candidate["unique_page_count"] == 19
    assert candidate["axis_counts"] == {"image_semantics": 20}
    assert candidate["human_verified"] is False
    assert candidate["score_eligible"] is False
    assert candidate["holdout"] is False
    assert len(candidate["attribute_coverage"]["data_source"]) == 9
    assert len(candidate["attribute_coverage"]["language"]) == 4
    assert len(candidate["attribute_coverage"]["layout"]) == 5

    old_fixed5_pages = {
        "PPT_linear-algebra primer_page_007",
        "color_textbook_教材全解1+1二年级上册英语上海牛津版_page_067",
        "magazine_TheEconomist.2024.03.02_page_028",
        "newspaper_Chicago Tribune_0801@magazinesclubnew_page_032",
        "page-a70b2ec9-379a-4e83-9f64-852c343ec8cd",
    }
    assert old_fixed5_pages <= {item["page_id"] for item in candidate["items"]}
    for item in candidate["items"]:
        assert item["axis"] == "image_semantics"
        assert item["reference_candidate"]["withheld"] is True
        assert item["selection_evidence"]["uses_semantic_reference"] is False
        assert item["selection_evidence"]["uses_model_prediction"] is False
        assert item["selection_evidence"]["uses_failure_score"] is False
        asset = ROOT / item["visual"]["path"]
        assert asset.is_file()
        assert hashlib.sha256(asset.read_bytes()).hexdigest() == item["visual"]["sha256"]


def test_image_semantics_review_page_is_utf8_and_embeds_all_assets(tmp_path: Path) -> None:
    payload = build_payload(CANDIDATES)
    assert len(payload["items"]) == 20
    output = render(CANDIDATES, tmp_path / "image-review.html")
    text = output.read_text(encoding="utf-8")
    assert text.count("data:image/jpeg;base64,") == 20
    assert "区域 Gold 独立审阅工作台" in text
    assert "不是 holdout" in text
    assert "锟" not in text
    assert "INDEPENDENT_REGION_GOLD_REVIEW" in text
