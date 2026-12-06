from __future__ import annotations

from pathlib import Path
import json
import zipfile

from worker.oss_store import OssStore
from worker.publication import build_publication
from pipeline.export.unified import render_document_outputs
from pipeline.protocol import validate_document, validate_html


ROOT = Path(__file__).resolve().parents[1]


def test_queue_schema_has_fencing_and_idempotency() -> None:
    sql = (ROOT / "worker" / "migrations" / "001_initial.sql").read_text(
        encoding="utf-8"
    )
    assert "lease_token" in sql
    assert "uq_jobs_tenant_idempotency" in sql
    assert "ENGINE=InnoDB" in sql
    migration = (
        ROOT / "worker" / "migrations" / "004_output_protocol_3_0_1.sql"
    ).read_text(encoding="utf-8")
    assert "output_protocol_version" in migration
    assert "attempt_count=0" in migration
    assert "SET output_protocol_version='3.0'" in migration
    catalog = (
        ROOT / "worker" / "migrations" / "005_execution_profile_catalog_3_0_1.sql"
    ).read_text(encoding="utf-8")
    assert catalog.count("'stable'") == 10
    assert "paddleocr-vl-3.7.0" not in catalog
    assert "ON DUPLICATE KEY UPDATE" in catalog


def test_claim_uses_skip_locked_and_explicit_client_utc8_time() -> None:
    source = (ROOT / "worker" / "db.py").read_text(encoding="utf-8")
    assert "FOR UPDATE SKIP LOCKED" in source
    assert "UTC_PLUS_8 = timezone(timedelta(hours=8))" in source
    assert "available_at <= %s" in source
    assert "lease_expires_at < %s" in source
    assert "lease_owner=%s AND lease_token=%s" in source
    service = (ROOT / "worker" / "service.py").read_text(encoding="utf-8")
    assert "while not lease_stop.wait" in service
    assert "process.terminate()" in service


def test_website_protocol_defines_commit_marker() -> None:
    protocol = (ROOT / "WEBSITE_COMPUTE_PROTOCOL.md").read_text(encoding="utf-8")
    assert "result-manifest.json" in protocol
    assert "最后上传" in protocol
    assert "0.0.0.0/0" in protocol


def test_oss_result_paths_separate_raw_and_normalized_content() -> None:
    assert OssStore.remote_relative("document.json") == "normalized/document.json"
    assert OssStore.remote_relative("raw/source.json") == "raw/source.json"
    assert OssStore.remote_relative("logs/stderr.log") == "raw/logs/stderr.log"
    assert (
        OssStore.remote_relative("validation/report.json")
        == "validation/report.json"
    )


def test_publication_has_fixed_web_entrypoints_and_one_debug_archive(
    tmp_path: Path,
) -> None:
    run_dir = tmp_path / "run"
    (run_dir / "raw").mkdir(parents=True)
    (run_dir / "logs").mkdir()
    (run_dir / "validation").mkdir()
    (run_dir / "raw" / "images").mkdir(parents=True)
    image = run_dir / "raw" / "images" / "figure.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    document = {
        "schema_version": "3.0.1",
        "run_id": "publication-test",
        "source": {
            "file_name": "source.pdf",
            "sha256": "0" * 64,
            "size_bytes": 1,
            "page_count": 1,
        },
        "recognition": {
            "framework": "mineru",
            "version": "3.4.4",
            "mode": "hybrid-high",
            "offline": True,
        },
        "blocks": [
            {
                "id": "p1-b1",
                "type": "heading",
                "page": 1,
                "reading_order": 0,
                "confidence": None,
                "confidence_source": "unavailable",
                "bbox": None,
                "level": 1,
                "text": "Heading",
                "markdown": "# Heading",
                "provenance": {
                    "framework": "mineru",
                    "framework_version": "3.4.4",
                    "mode": "hybrid-high",
                    "page": 1,
                    "raw_type": "title",
                },
            },
            {
                "id": "p1-b2",
                "type": "paragraph",
                "page": 1,
                "reading_order": 1,
                "confidence": None,
                "confidence_source": "unavailable",
                "bbox": None,
                "text": "Text for copy.",
                "markdown": "Text for copy.",
                "provenance": {
                    "framework": "mineru",
                    "framework_version": "3.4.4",
                    "mode": "hybrid-high",
                    "page": 1,
                    "raw_type": "text",
                },
            },
            {
                "id": "p1-b3",
                "type": "image",
                "page": 1,
                "reading_order": 2,
                "confidence": None,
                "confidence_source": "unavailable",
                "bbox": None,
                "image": {
                    "asset_ref": "asset-p1-b3",
                    "alt": "Figure",
                    "caption": "",
                },
                "provenance": {
                    "framework": "mineru",
                    "framework_version": "3.4.4",
                    "mode": "hybrid-high",
                    "page": 1,
                    "raw_type": "image",
                    "source_asset": "images/figure.png",
                },
            },
        ],
    }
    validate_document(document)
    (run_dir / "document.json").write_text(
        json.dumps(document), encoding="utf-8"
    )
    render_document_outputs(document, run_dir, run_dir / "raw")
    (run_dir / "run.json").write_text("{}", encoding="utf-8")
    (run_dir / "raw" / "framework.json").write_text("{}", encoding="utf-8")
    (run_dir / "logs" / "stderr.log").write_text("", encoding="utf-8")
    (run_dir / "validation" / "report.json").write_text(
        json.dumps({"summary": {"fail": 0, "warn": 0}}),
        encoding="utf-8",
    )

    artifacts = build_publication(run_dir, tmp_path / "publication")
    assert [item.role for item in artifacts] == [
        "structured",
        "markdown",
        "plain_text",
        "preview_html",
        "validation",
        "debug",
    ]
    assert [item.oss_relative_key for item in artifacts] == [
        "result/document.json",
        "result/document.md",
        "result/document.txt",
        "result/document.html",
        "result/validation.json",
        "debug.zip",
    ]
    preview = next(item.path for item in artifacts if item.role == "preview_html")
    preview_value = preview.read_text(encoding="utf-8")
    assert 'name="falconest-output-schema" content="3.0.1"' in preview_value
    validate_html(document, preview_value)
    assert 'src="assets/' not in preview_value
    assert 'href="assets/' not in preview_value
    assert "data:image/png;base64," in preview_value
    plain = next(item.path for item in artifacts if item.role == "plain_text")
    assert plain.read_text(encoding="utf-8") == (
        "Heading\n\nText for copy.\n\nFigure\n"
    )
    debug = next(item.path for item in artifacts if item.role == "debug")
    with zipfile.ZipFile(debug) as archive:
        assert "document.docx" in archive.namelist()
        assert "raw/framework.json" in archive.namelist()
        assert "validation/report.json" in archive.namelist()
