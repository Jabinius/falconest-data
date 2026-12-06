from scripts.run_budgeted_ocr_specialist_scheduler import schedule


def test_scheduler_uses_only_text_length_and_keeps_unselected_pages() -> None:
    document = {
        "source": {"page_count": 2},
        "blocks": [
            {"page": 1, "type": "paragraph", "text": "x" * 50},
            {"page": 2, "type": "paragraph", "text": "x" * 5},
        ],
    }
    run = {
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": "2026-01-01T00:00:01+00:00",
    }
    glm = {
        "runtime": {"model_load_seconds": 0.1},
        "records": [
            {"page": 1, "status": "COMPLETED", "text": "one", "elapsed_seconds": 1},
            {"page": 2, "status": "COMPLETED", "text": "two", "elapsed_seconds": 1},
        ],
    }
    result = schedule(
        paddle_document=document,
        paddle_run=run,
        glm_experiment=glm,
        hard_seconds_per_100_pages=110,
        reserve_ratio=0,
        per_page_safety_factor=1,
    )
    assert result["selected_pages"] == [2]
    assert len(result["pages"]) == 2
    assert result["pages"][0]["merged_text"] == "x" * 50
    assert result["policy"]["gold_used"] is False
