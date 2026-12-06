from __future__ import annotations

from scripts.run_olmocr_dev_experiment import (
    _category,
    _prediction_relative_path,
    _run_id,
    _source_relative_path,
)


def test_generic_dev_runner_maps_omnidocbench_paths_and_category() -> None:
    item = {
        "id": "book_en_国外数学教材",
        "pdf_path": "pdf_pages/page.pdf",
        "image_path": "images/page.png",
        "page_attribute": {"data_source": "book"},
    }

    assert _source_relative_path(item).as_posix() == "pdf_pages/page.pdf"
    assert _prediction_relative_path(item).as_posix() == "page.md"
    assert _category(item) == "book"
    assert _run_id(item["id"], "mineru", "hybrid-high").startswith("ob-")
    assert "国外" not in _run_id(item["id"], "mineru", "hybrid-high")


def test_generic_dev_runner_preserves_existing_olmocr_run_ids() -> None:
    assert _run_id(
        "009fd5fc925eee086690", "mineru", "hybrid-high"
    ) == "ob-009fd5fc92-mu-hybrid"
