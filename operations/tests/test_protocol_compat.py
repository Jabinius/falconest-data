from __future__ import annotations

from operations.admin_api.protocol_compat import parse_document, parse_result_manifest


def test_legacy_manifest_maps_debug_archive_without_rewriting_source_key() -> None:
    value = {
        "schema_version": "3.0",
        "artifacts": [
            {
                "role": "debug_archive",
                "name": "debug.zip",
                "key": "documents/t/j/attempts/1/archive/debug.zip",
            }
        ],
        "entrypoints": {
            "debug_archive": "documents/t/j/attempts/1/archive/debug.zip"
        },
    }
    parsed = parse_result_manifest(value)
    assert parsed["compatibility"]["mode"] == "legacy-read-only"
    assert parsed["artifacts"][0]["role"] == "debug"
    assert parsed["artifacts"][0]["legacy_role"] == "debug_archive"
    assert parsed["artifacts"][0]["legacy_key"].endswith("archive/debug.zip")
    assert parsed["entrypoints"]["debug"].endswith("archive/debug.zip")


def test_legacy_pages_document_is_flattened_for_read_only_display() -> None:
    parsed = parse_document(
        {
            "schema_version": "1.0",
            "pages": [
                {
                    "page_number": 2,
                    "blocks": [
                        {
                            "type": "equation",
                            "latex": "x^2",
                            "reading_order": 99,
                        },
                        {"type": "page_footnote", "text": "Footnote"},
                    ],
                }
            ],
        }
    )
    assert parsed["compatibility"]["mode"] == "legacy-read-only"
    assert [block["type"] for block in parsed["blocks"]] == [
        "formula",
        "paragraph",
    ]
    assert [block["reading_order"] for block in parsed["blocks"]] == [0, 1]
    assert all(block["confidence"] is None for block in parsed["blocks"])
    assert parsed["blocks"][1]["semantic_role"] == "footnote"
