from __future__ import annotations

import argparse
import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
LANGUAGES = ("de", "fr", "it", "pt")
OFFICIAL_RELEASE = "https://github.com/doc-analysis/XFUND/releases/tag/v1.0"
LICENSE = "CC-BY-NC-SA-4.0"


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _relative(path: Path) -> str:
    resolved = path.resolve()
    try:
        value = resolved.relative_to(ROOT)
    except ValueError:
        value = resolved
    return str(value).replace("\\", "/")


def _dev_ids(path: Path) -> set[str]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    return {str(page["official_document_id"]) for page in value.get("pages", [])}


def freeze(
    external_root: Path,
    development_manifest: Path,
    case_root: Path,
    seal_root: Path,
    offset: int = 5,
    per_language: int = 5,
    minimum_strict_span_recall: float | None = None,
    minimum_fuzzy_90_span_recall: float | None = None,
    maximum_wall_seconds: float | None = None,
    reference_candidate: str | None = None,
    test_candidate: str | None = None,
    noninferiority_margin: float | None = None,
    exclusion_manifests: list[Path] | None = None,
) -> dict[str, Any]:
    external_root = external_root.resolve()
    development_manifest = development_manifest.resolve()
    case_root = case_root.resolve()
    seal_root = seal_root.resolve()
    if case_root.exists() or seal_root.exists():
        raise FileExistsError("Refusing to overwrite a frozen case or seal directory")
    if offset < 0 or per_language < 1:
        raise ValueError("offset must be non-negative and per-language must be positive")
    thresholds = (
        minimum_strict_span_recall,
        minimum_fuzzy_90_span_recall,
        maximum_wall_seconds,
    )
    if any(value is not None for value in thresholds) and not all(
        value is not None for value in thresholds
    ):
        raise ValueError("All absolute acceptance thresholds must be supplied together")
    if noninferiority_margin is not None and not (
        reference_candidate and test_candidate
    ):
        raise ValueError("Non-inferiority requires reference and test candidate names")

    exclusion_manifests = [path.resolve() for path in (exclusion_manifests or [])]
    development_ids = _dev_ids(development_manifest)
    excluded_ids = set(development_ids)
    for path in exclusion_manifests:
        excluded_ids.update(_dev_ids(path))
    assets = case_root / "source-assets"
    assets.mkdir(parents=True)
    selected_inputs: list[dict[str, Any]] = []
    sealed_documents: list[dict[str, Any]] = []
    official_assets: list[dict[str, Any]] = []
    page_number = 0
    for language in LANGUAGES:
        json_path = external_root / f"{language}.val.json"
        zip_path = external_root / f"{language}.val.zip"
        if not json_path.is_file() or not zip_path.is_file():
            raise FileNotFoundError(f"Missing XFUND asset for {language}")
        annotation_bytes = json_path.read_bytes()
        annotation = json.loads(annotation_bytes.decode("utf-8", errors="strict"))
        if annotation.get("lang") != language or annotation.get("split") != "val":
            raise ValueError(f"Unexpected annotation identity: {json_path}")
        documents = annotation.get("documents")
        if not isinstance(documents, list) or len(documents) < offset + per_language:
            raise ValueError(f"Insufficient documents: {json_path}")
        official_assets.extend(
            [
                {"name": json_path.name, "bytes": len(annotation_bytes), "sha256": _sha_bytes(annotation_bytes)},
                {"name": zip_path.name, "bytes": zip_path.stat().st_size, "sha256": _sha(zip_path)},
            ]
        )
        chosen = documents[offset : offset + per_language]
        with zipfile.ZipFile(zip_path) as archive:
            corrupt = archive.testzip()
            if corrupt is not None:
                raise ValueError(f"Corrupt archive member: {zip_path}:{corrupt}")
            members = set(archive.namelist())
            for document in chosen:
                document_id = str(document["id"])
                if document_id in excluded_ids:
                    raise ValueError(f"Development/prior-holdout overlap: {document_id}")
                member = f"{document_id}.jpg"
                if member not in members:
                    raise FileNotFoundError(f"{member} missing from {zip_path}")
                payload = archive.read(member)
                with Image.open(io.BytesIO(payload)) as image:
                    image.verify()
                destination = assets / member
                destination.write_bytes(payload)
                with Image.open(destination) as image:
                    width, height = image.size
                page_number += 1
                selected_inputs.append(
                    {
                        "page": page_number,
                        "language": language,
                        "official_document_id": document_id,
                        "official_uid": str(document.get("uid") or ""),
                        "source_asset": f"source-assets/{member}",
                        "source_asset_sha256": _sha_bytes(payload),
                        "pixel_width": width,
                        "pixel_height": height,
                    }
                )
                sealed_documents.append(
                    {
                        "page": page_number,
                        "language": language,
                        "official_document_id": document_id,
                        "official_record": document,
                    }
                )

    page_images = [
        Image.open(case_root / str(record["source_asset"])).convert("RGB")
        for record in selected_inputs
    ]
    source_pdf = case_root / "source.pdf"
    try:
        page_images[0].save(
            source_pdf,
            format="PDF",
            save_all=True,
            append_images=page_images[1:],
            resolution=200,
            quality=95,
        )
    finally:
        for image in page_images:
            image.close()

    selected_ids = [record["official_document_id"] for record in selected_inputs]
    selection_fingerprint = _sha_bytes("\n".join(selected_ids).encode("utf-8"))
    created_at = datetime.now(UTC).isoformat()
    input_manifest = {
        "schema_version": "xfund-multilingual-forms-holdout-input-1.0",
        "status": "FROZEN_INPUTS_GOLD_SEPARATE",
        "created_at": created_at,
        "source_dataset": {
            "name": "XFUND",
            "release": "v1.0",
            "official_release": OFFICIAL_RELEASE,
            "license": LICENSE,
            "official_assets": official_assets,
        },
        "selection": {
            "languages": list(LANGUAGES),
            "split": "official validation",
            "rule": f"records [{offset}:{offset + per_language}] in official JSON order for every language",
            "offset": offset,
            "per_language": per_language,
            "pages": len(selected_inputs),
            "selection_fingerprint_sha256": selection_fingerprint,
            "gold_fields_used_to_select": False,
            "difficulty_used_to_select": False,
        },
        "development_manifest": _relative(development_manifest),
        "development_manifest_sha256": _sha(development_manifest),
        "additional_exclusion_manifests": [
            {"path": _relative(path), "sha256": _sha(path)}
            for path in exclusion_manifests
        ],
        "development_overlap_count": 0,
        "prior_holdout_overlap_count": 0,
        "source_pdf": "source.pdf",
        "source_pdf_sha256": _sha(source_pdf),
        "source_pdf_bytes": source_pdf.stat().st_size,
        "source_representation": {
            "kind": "official-raster-images-wrapped-as-pdf",
            "assumed_image_dpi": 200,
            "native_pdf_object_layer_expected": False,
        },
        "pages": selected_inputs,
        "contains_gold_annotations": False,
        "holdout": True,
        "gold_opened_for_scoring": False,
        "score_eligible_scope": ["annotated text spans", "entity labels", "key-value linking relations"],
        "not_gold": [
            "complete reading order",
            "unannotated decorative text",
            "table cell topology",
            "font/style identity",
            "natural-language image semantics",
            "native PDF form controls",
        ],
        "claim_boundary": (
            "The input manifest exposes no annotation payload. This holdout can score only the "
            "official XFUND annotation scope and cannot prove complete PDF-to-rich-text fidelity."
        ),
    }
    input_manifest_path = case_root / "manifest.json"
    _write(input_manifest_path, input_manifest)

    sealed_gold = {
        "schema_version": "xfund-multilingual-forms-sealed-gold-1.0",
        "status": "SEALED_NOT_OPENED_FOR_SCORING",
        "created_at": created_at,
        "selection_fingerprint_sha256": selection_fingerprint,
        "pages": sealed_documents,
        "holdout": True,
        "opened_for_scoring": False,
    }
    sealed_gold_path = seal_root / "sealed-gold.json"
    _write(sealed_gold_path, sealed_gold)
    access_log_path = seal_root / "gold-access-log.json"
    _write(
        access_log_path,
        {
            "schema_version": "falconest-holdout-gold-access-log-1.0",
            "status": "UNOPENED",
            "events": [],
        },
    )
    strategy = {
        "schema_version": "falconest-xfund-holdout-strategy-freeze-1.0",
        "status": "FROZEN_AWAITING_PREDICTIONS",
        "created_at": created_at,
        "policy_locked": True,
        "case_manifest": _relative(input_manifest_path),
        "case_manifest_sha256": _sha(input_manifest_path),
        "source_pdf_sha256": input_manifest["source_pdf_sha256"],
        "sealed_gold": _relative(sealed_gold_path),
        "sealed_gold_sha256": _sha(sealed_gold_path),
        "gold_access_log": _relative(access_log_path),
        "selection_fingerprint_sha256": selection_fingerprint,
        "pages": len(selected_inputs),
        "languages": list(LANGUAGES),
        "prediction_policy": {
            "candidate_implementation_and_configuration_must_be_hashed_before_conversion": True,
            "all_pages_must_have_predictions": True,
            "failed_or_empty_predictions_must_be_preserved": True,
            "gold_may_be_opened_only_after_prediction_artifact_seal": True,
            "no_overwrite_or_rescore_after_gold_open": True,
        },
        "acceptance_contract": {
            "frozen_before_predictions": all(value is not None for value in thresholds),
            "scope": "official XFUND annotated text only",
            "minimum_strict_span_recall": minimum_strict_span_recall,
            "minimum_fuzzy_90_span_recall": minimum_fuzzy_90_span_recall,
            "maximum_wall_seconds": maximum_wall_seconds,
            "required_represented_pages": len(selected_inputs),
            "maximum_unicode_replacement_characters": 0,
            "reference_candidate": reference_candidate,
            "test_candidate": test_candidate,
            "strict_span_noninferiority_margin": noninferiority_margin,
            "ranking": [
                "strict_span_recall descending",
                "fuzzy_90_span_recall descending",
                "wall_seconds ascending",
            ],
            "cannot_promote_full_richtext": True,
        },
        "score_scope": input_manifest["score_eligible_scope"],
        "excluded_claims": input_manifest["not_gold"],
        "holdout": True,
        "gold_opened": False,
        "claim_boundary": (
            "This freeze proves selection/input isolation and future score order. It is not a "
            "score, and its XFUND labels do not cover full rich-text or visual fidelity."
        ),
    }
    strategy_path = seal_root / "strategy-freeze.json"
    _write(strategy_path, strategy)
    return {
        "case": str(case_root),
        "seal": str(seal_root),
        "pages": len(selected_inputs),
        "languages": list(LANGUAGES),
        "development_overlap_count": 0,
        "source_pdf_sha256": input_manifest["source_pdf_sha256"],
        "selection_fingerprint_sha256": selection_fingerprint,
        "strategy_sha256": _sha(strategy_path),
        "gold_opened": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Freeze a label-independent XFUND multilingual holdout.")
    parser.add_argument("--external-root", required=True, type=Path)
    parser.add_argument("--development-manifest", required=True, type=Path)
    parser.add_argument("--case-root", required=True, type=Path)
    parser.add_argument("--seal-root", required=True, type=Path)
    parser.add_argument("--offset", type=int, default=5)
    parser.add_argument("--per-language", type=int, default=5)
    parser.add_argument("--minimum-strict-span-recall", type=float)
    parser.add_argument("--minimum-fuzzy-90-span-recall", type=float)
    parser.add_argument("--maximum-wall-seconds", type=float)
    parser.add_argument("--reference-candidate")
    parser.add_argument("--test-candidate")
    parser.add_argument("--noninferiority-margin", type=float)
    parser.add_argument("--exclude-manifest", action="append", type=Path, default=[])
    args = parser.parse_args()
    result = freeze(
        args.external_root,
        args.development_manifest,
        args.case_root,
        args.seal_root,
        args.offset,
        args.per_language,
        args.minimum_strict_span_recall,
        args.minimum_fuzzy_90_span_recall,
        args.maximum_wall_seconds,
        args.reference_candidate,
        args.test_candidate,
        args.noninferiority_margin,
        args.exclude_manifest,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
