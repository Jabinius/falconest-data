from __future__ import annotations

import json
from pathlib import Path

from pypdf import PdfWriter

from pipeline.adapters.resilient_local_pdf import ResilientLocalPdfAdapter
from pipeline.normalize.document import normalize_document
from pipeline.protocol import validate_document
from pipeline.validation.semantic_probes import probe_pdf_semantic_risks


def _blank_pdf(path: Path, pages: int = 2) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    with path.open("wb") as handle:
        writer.write(handle)


def test_native_text_profile_flags_blank_pages_without_gold(tmp_path: Path) -> None:
    source = tmp_path / "blank.pdf"
    _blank_pdf(source)
    profile = ResilientLocalPdfAdapter._native_text_profile(source)
    assert profile["page_count"] == 2
    assert profile["scan_candidate_pages"] == [1, 2]
    assert profile["scan_page_ratio"] == 1.0
    assert profile["gold_used"] is False


def test_risk_page_policy_routes_structural_risks_without_gold() -> None:
    pages, names = ResilientLocalPdfAdapter._risk_pages(
        {
            "pages": [
                {"page": 1, "risks": {"formula_structure": True}, "gold_used": False},
                {"page": 2, "risks": {"text_extractor_disagreement": True}, "gold_used": False},
                {"page": 3, "risks": {"hidden_or_nonvisible_text": True}, "gold_used": False},
            ]
        }
    )
    assert pages == [1, 2]
    assert "formula_structure" in names
    assert "text_extractor_disagreement" in names
    assert "hidden_or_nonvisible_text" not in names


def test_resilient_normalizes_selected_paddle_scan_result(tmp_path: Path) -> None:
    source = tmp_path / "scan.pdf"
    _blank_pdf(source, pages=1)
    raw_root = tmp_path / "raw"
    scan_root = raw_root / "paddle-scan-specialist"
    scan_root.mkdir(parents=True)
    structured = scan_root / "_falconest_paddle_pages.json"
    structured.write_text(
        json.dumps(
            {
                "paddleocr_vl_pages": [
                    {
                        "page_index": 0,
                        "parsing_res_list": [
                            {
                                "block_label": "text",
                                "block_content": "Editable scan text",
                                "block_bbox": [10, 20, 180, 60],
                                "block_id": 1,
                                "block_order": 1,
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    route = {
        "selected": "paddleocr-vl",
        "policy": "native-text-profile-then-paddle-whole-document-for-mostly-scan-else-opendataloader-else-native-object",
        "scan_profile": {"scan_page_ratio": 1.0},
        "scan_specialist_requested": True,
        "scan_specialist_completed": True,
        "whole_document_paddle_threshold": 0.8,
    }
    (raw_root / "conversion-route.json").write_text(
        json.dumps(route), encoding="utf-8"
    )
    document = normalize_document(
        source=source,
        framework="resilient-local-pdf",
        version="1.3.0",
        mode="semantic-first-scan-document-fallback",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="scan-aware-test",
        raw_root=raw_root,
    )
    validate_document(document)
    assert document["blocks"][0]["text"] == "Editable scan text"
    assert document["blocks"][0]["provenance"]["framework"] == "paddleocr-vl"
    risks = probe_pdf_semantic_risks(source, document)
    assert "scan_document_ocr_requires_review" in {
        item["code"] for item in risks["warnings"]
    }


def test_hybrid_normalizes_nested_primary_scan_result(tmp_path: Path) -> None:
    """The hybrid adapter keeps the primary payload below raw/primary."""
    source = tmp_path / "hybrid-scan.pdf"
    _blank_pdf(source, pages=1)
    raw_root = tmp_path / "raw"
    primary_root = raw_root / "primary"
    scan_root = primary_root / "paddle-scan-specialist"
    scan_root.mkdir(parents=True)
    structured = scan_root / "_falconest_paddle_pages.json"
    structured.write_text(
        json.dumps(
            {
                "paddleocr_vl_pages": [
                    {
                        "page_index": 0,
                        "parsing_res_list": [
                            {
                                "block_label": "text",
                                "block_content": "Nested hybrid text",
                                "block_bbox": [10, 20, 180, 60],
                                "block_id": 1,
                                "block_order": 1,
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (primary_root / "conversion-route.json").write_text(
        json.dumps(
            {
                "selected": "paddleocr-vl",
                "scan_specialist_completed": True,
                "scan_specialist_requested": True,
            }
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="hybrid-workflow",
        version="1.0.0",
        mode="offline-routed",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="hybrid-scan-test",
        raw_root=raw_root,
    )
    validate_document(document)
    assert document["recognition"]["framework"] == "hybrid-workflow"
    assert any(
        block.get("text") == "Nested hybrid text" for block in document["blocks"]
    )
    assert document["page_fusion"]["status"] == "COMPLETED"


def test_scan_specialist_failure_is_critical(tmp_path: Path) -> None:
    source = tmp_path / "scan.pdf"
    _blank_pdf(source, pages=1)
    document = {
        "source": {"page_count": 1},
        "recognition": {"framework": "resilient-local-pdf"},
        "blocks": [],
        "facsimile": {"pages": [{"page": 1}]},
        "pdf_object_layer": {
            "xfa_present": False,
            "structure_tree_present": False,
            "acroform": {"fields": []},
            "annotations": [],
        },
        "conversion_route": {
            "policy": "native-text-profile-then-paddle-whole-document-for-mostly-scan-else-opendataloader-else-native-object",
            "scan_profile": {"scan_page_ratio": 1.0},
            "scan_specialist_requested": True,
            "scan_specialist_completed": False,
            "scan_specialist_error": "service unavailable",
            "whole_document_paddle_threshold": 0.8,
        },
    }
    risks = probe_pdf_semantic_risks(source, document)
    assert "scan_pages_without_full_ocr" in {
        item["code"] for item in risks["critical"]
    }


def test_page_fusion_replaces_only_scan_candidate_pages(tmp_path: Path) -> None:
    source = tmp_path / "mixed.pdf"
    _blank_pdf(source, pages=2)
    raw_root = tmp_path / "raw"
    primary_root = raw_root / "opendataloader"
    scan_root = raw_root / "paddle-scan-specialist"
    primary_root.mkdir(parents=True)
    scan_root.mkdir(parents=True)
    structured = primary_root / "source.json"
    structured.write_text(
        json.dumps(
            {
                "kids": [
                    {
                        "type": "paragraph",
                        "page number": 1,
                        "content": "Native page retained",
                    },
                    {
                        "type": "paragraph",
                        "page number": 2,
                        "content": "Empty primary scan shell",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (scan_root / "_falconest_paddle_pages.json").write_text(
        json.dumps(
            {
                "paddleocr_vl_pages": [
                    {
                        "page_index": 0,
                        "parsing_res_list": [
                            {
                                "block_label": "text",
                                "block_content": "Paddle page one must not replace native",
                                "block_bbox": [10, 10, 100, 30],
                                "block_id": 1,
                                "block_order": 1,
                            }
                        ],
                    },
                    {
                        "page_index": 1,
                        "parsing_res_list": [
                            {
                                "block_label": "text",
                                "block_content": "Paddle scan page restored",
                                "block_bbox": [10, 10, 100, 30],
                                "block_id": 2,
                                "block_order": 1,
                            }
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    route = {
        "selected": "hybrid-page-fusion",
        "policy": "native-text-profile-then-paddle-per-scan-page-plus-opendataloader-native-pages",
        "scan_profile": {"scan_page_ratio": 0.5},
        "scan_specialist_requested": True,
        "scan_specialist_completed": True,
        "page_fusion_requested": True,
        "page_fusion_completed": True,
        "page_fusion_pages": [2],
        "whole_document_paddle_threshold": 0.8,
    }
    (raw_root / "conversion-route.json").write_text(
        json.dumps(route), encoding="utf-8"
    )
    document = normalize_document(
        source=source,
        framework="resilient-local-pdf",
        version="1.4.0",
        mode="semantic-first-page-fusion",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="page-fusion-test",
        raw_root=raw_root,
    )
    validate_document(document)
    texts = [str(block.get("text") or "") for block in document["blocks"]]
    assert "Native page retained" in texts
    assert "Paddle scan page restored" in texts
    assert "Empty primary scan shell" not in texts
    assert "Paddle page one must not replace native" not in texts
    assert document["page_fusion"]["scan_candidate_pages"] == [2]
    assert document["page_fusion"]["paddle_blocks_added"] == 1
    risks = probe_pdf_semantic_risks(source, document)
    assert "scan_page_fusion_requires_review" in {
        item["code"] for item in risks["warnings"]
    }
