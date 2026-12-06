from __future__ import annotations

from pipeline.normalize.native_text_coverage import (
    mark_undecodable_glyphs,
    mojibake_marker_count,
    sanitize_block_replacement_characters,
    missing_native_lines,
    token_recall,
)


def test_mojibake_detector_is_strict_and_does_not_flag_normal_chinese() -> None:
    assert mojibake_marker_count("关于四季有许多英语的美文。") == 0
    assert mojibake_marker_count("CafÃ© Â— dÃ©jÃ  vu") > 0
    assert mojibake_marker_count("private-use \ue044") > 0


def test_missing_native_lines_keeps_only_severely_omitted_lines() -> None:
    source = (
        "The first paragraph is already represented in the primary output.\n"
        "The second paragraph contains omitted determinant proof details.\n"
        "x = 1\n"
    )
    output = "The first paragraph is already represented in the primary output."
    assert missing_native_lines(source, output) == [
        "The second paragraph contains omitted determinant proof details."
    ]


def test_native_token_recall_is_multiset_based() -> None:
    assert token_recall("alpha alpha beta", "alpha beta") == 2 / 3
    assert token_recall("", "anything") is None


def test_replacement_characters_become_explicit_review_markers() -> None:
    rendered, count = mark_undecodable_glyphs("a\ufffd\ufffdb\ufffd")
    assert rendered == "a⟦UNDECODABLE_GLYPH×2⟧b⟦UNDECODABLE_GLYPH×1⟧"
    assert count == 3


def test_block_replacement_characters_are_audited_without_raw_glyphs() -> None:
    blocks = [
        {
            "id": "p1-b1",
            "text": "bad \ufffd text",
            "markdown": "bad \ufffd text",
            "natural_language": {
                "text": "bad \ufffd text",
                "source": "model",
                "complete": True,
                "requires_review": False,
            },
            "provenance": {"raw_block_id": 11},
        }
    ]
    assert sanitize_block_replacement_characters(blocks) == 3
    block = blocks[0]
    assert "\ufffd" not in str(block)
    assert block["text"] == "bad ⟦UNDECODABLE_GLYPH×1⟧ text"
    assert block["requires_review"] is True
    assert block["natural_language"]["complete"] is False
    assert block["undecodable_glyph_audit"]["count"] == 3
    assert block["undecodable_glyph_audit"]["raw_recognizer_evidence_preserved"] is True
