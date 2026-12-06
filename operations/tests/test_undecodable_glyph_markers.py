from __future__ import annotations

from pipeline.normalize.native_text_coverage import (
    RAW_UNDECODABLE_GLYPH_MARKER,
    mark_undecodable_glyphs,
    sanitize_block_replacement_characters,
)


def test_raw_ascii_glyph_markers_are_counted_and_compacted() -> None:
    rendered, count = mark_undecodable_glyphs(
        f"A{RAW_UNDECODABLE_GLYPH_MARKER}{RAW_UNDECODABLE_GLYPH_MARKER}B"
    )
    assert rendered == "A⟦UNDECODABLE_GLYPH×2⟧B"
    assert count == 2


def test_legacy_replacement_characters_remain_audited() -> None:
    rendered, count = mark_undecodable_glyphs("A\ufffd\ufffdB")
    assert rendered == "A⟦UNDECODABLE_GLYPH×2⟧B"
    assert count == 2


def test_sanitizer_marks_ascii_sentinel_blocks_for_review() -> None:
    blocks = [
        {
            "text": f"A{RAW_UNDECODABLE_GLYPH_MARKER}B",
            "natural_language": {"complete": True, "requires_review": False},
        }
    ]
    count = sanitize_block_replacement_characters(blocks)
    assert count == 1
    assert blocks[0]["text"] == "A⟦UNDECODABLE_GLYPH×1⟧B"
    assert blocks[0]["requires_review"] is True
    assert blocks[0]["undecodable_glyph_audit"]["count"] == 1
    assert blocks[0]["natural_language"] == {
        "complete": False,
        "requires_review": True,
    }
