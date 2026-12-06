from __future__ import annotations

from pipeline.routing.pdf_region_risk import is_dense_tiny_raster
from scripts.analyze_pdf_region_risk import analyze_page


def _page(text_objects: list[dict], lines: list[list[float]] | None = None) -> dict:
    return {
        "page": 1,
        "width": 600.0,
        "height": 800.0,
        "text_objects": text_objects,
        "horizontal_lines": lines or [],
    }


def test_cross_extractor_disagreement_routes_to_layout_audit() -> None:
    result = analyze_page(_page([]), pypdf_text_characters=500)
    assert result["risks"]["text_extractor_disagreement"] is True
    assert "dual-extractor-layout-audit" in result["specialists"]
    assert result["gold_used"] is False


def test_formula_and_columns_create_region_candidates() -> None:
    objects = [
        {"text": "∑ x_i", "bbox": [20, 700, 220, 720], "font_size": 10, "styles": []},
        {"text": "left text", "bbox": [20, 650, 220, 670], "font_size": 10, "styles": []},
        {"text": "left more", "bbox": [20, 600, 220, 620], "font_size": 10, "styles": []},
        {"text": "right text", "bbox": [360, 700, 560, 720], "font_size": 10, "styles": []},
        {"text": "right more", "bbox": [360, 650, 560, 670], "font_size": 10, "styles": []},
        {"text": "right end", "bbox": [360, 600, 560, 620], "font_size": 10, "styles": []},
    ]
    result = analyze_page(_page(objects), pypdf_text_characters=54)
    assert result["risks"]["formula_structure"] is True
    assert result["risks"]["multi_column_order"] is True
    roles = {item["role"] for item in result["candidate_regions"]}
    assert "formula-candidate" in roles
    assert "left-column-candidate" in roles
    assert "right-column-candidate" in roles


def test_single_column_rows_do_not_trigger_two_column_risk() -> None:
    objects = [
        {
            "text": f"This is a complete single column line {index}",
            "bbox": [40, 700 - index * 30, 560, 718 - index * 30],
            "font_size": 10,
            "styles": [],
        }
        for index in range(8)
    ]
    result = analyze_page(_page(objects), pypdf_text_characters=320)
    assert result["risks"]["multi_column_order"] is False
    assert result["features"]["column_signal"]["split_rows"] == 0


def test_formula_candidates_are_clustered_instead_of_page_union() -> None:
    objects = [
        {"text": "∑", "bbox": [50, 700, 65, 720], "font_size": 10, "styles": []},
        {"text": "x", "bbox": [70, 700, 85, 720], "font_size": 10, "styles": ["subscript"]},
        {"text": "∫", "bbox": [350, 200, 365, 225], "font_size": 10, "styles": []},
        {"text": "y", "bbox": [370, 200, 385, 225], "font_size": 10, "styles": ["superscript"]},
    ]
    result = analyze_page(_page(objects), pypdf_text_characters=4)
    formula_regions = [
        item for item in result["candidate_regions"]
        if item["role"] == "formula-candidate"
    ]
    assert len(formula_regions) == 2
    assert max(item["area_ratio"] for item in formula_regions) < 0.02


def test_dense_tiny_raster_requires_density_and_missing_text_layer() -> None:
    assert is_dense_tiny_raster(
        missing_text_layer=True,
        ink_ratio=0.72,
        components_per_megapixel=4657,
        active_row_ratio=1.0,
    )
    assert not is_dense_tiny_raster(
        missing_text_layer=True,
        ink_ratio=0.09,
        components_per_megapixel=9000,
        active_row_ratio=0.82,
    )
    assert not is_dense_tiny_raster(
        missing_text_layer=False,
        ink_ratio=0.72,
        components_per_megapixel=4657,
        active_row_ratio=1.0,
    )
