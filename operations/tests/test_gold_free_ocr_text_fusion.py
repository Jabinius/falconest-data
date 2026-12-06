from scripts.run_gold_free_ocr_text_fusion import merge_page


def test_gold_free_fusion_appends_unique_lines_without_replacing_primary() -> None:
    result = merge_page(
        "Primary exact line\nShared exact line",
        "Shared exact line\nUnique supplement line",
        0.95,
    )
    assert result["paddle_text"].startswith("Primary exact line")
    assert result["appended_lines"] == ["Unique supplement line"]
    assert result["counts"]["skipped_contained"] == 1
