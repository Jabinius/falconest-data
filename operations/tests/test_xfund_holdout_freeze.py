from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from scripts.freeze_xfund_multilingual_forms_holdout import LANGUAGES, freeze


def _write_fixture(root: Path, gold_suffix: str) -> tuple[Path, Path]:
    external = root / "external"
    external.mkdir(parents=True)
    development_pages = []
    for language_index, language in enumerate(LANGUAGES):
        documents = []
        zip_path = external / f"{language}.val.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            for index in range(10):
                document_id = f"{language}_val_{index}"
                image_path = root / f"{document_id}.jpg"
                Image.new(
                    "RGB",
                    (80, 100),
                    (40 + language_index * 20, 50 + index, 60),
                ).save(image_path, "JPEG")
                archive.write(image_path, f"{document_id}.jpg")
                image_path.unlink()
                documents.append(
                    {
                        "id": document_id,
                        "uid": f"uid-{document_id}",
                        "document": [
                            {"id": 1, "text": f"secret-{gold_suffix}-{language}-{index}"}
                        ],
                    }
                )
                if index < 5:
                    development_pages.append({"official_document_id": document_id})
        (external / f"{language}.val.json").write_text(
            json.dumps({"lang": language, "split": "val", "documents": documents}),
            encoding="utf-8",
        )
    development = root / "development.json"
    development.write_text(json.dumps({"pages": development_pages}), encoding="utf-8")
    return external, development


def test_freeze_is_disjoint_and_gold_content_cannot_change_selection(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    external_a, dev_a = _write_fixture(first, "a")
    external_b, dev_b = _write_fixture(second, "b")
    result_a = freeze(external_a, dev_a, first / "case", first / "seal")
    result_b = freeze(external_b, dev_b, second / "case", second / "seal")

    manifest_a = json.loads((first / "case/manifest.json").read_text(encoding="utf-8"))
    manifest_b = json.loads((second / "case/manifest.json").read_text(encoding="utf-8"))
    ids_a = [page["official_document_id"] for page in manifest_a["pages"]]
    ids_b = [page["official_document_id"] for page in manifest_b["pages"]]
    assert ids_a == ids_b
    assert ids_a == [f"{language}_val_{index}" for language in LANGUAGES for index in range(5, 10)]
    assert result_a["selection_fingerprint_sha256"] == result_b["selection_fingerprint_sha256"]
    assert result_a["source_pdf_sha256"] == result_b["source_pdf_sha256"]
    assert manifest_a["contains_gold_annotations"] is False
    assert all("annotations" not in page and "document" not in page for page in manifest_a["pages"])
    assert manifest_a["development_overlap_count"] == 0
    assert manifest_a["holdout"] is True
    assert manifest_a["gold_opened_for_scoring"] is False
    assert result_a["gold_opened"] is False

    gold_a = (first / "seal/sealed-gold.json").read_bytes()
    gold_b = (second / "seal/sealed-gold.json").read_bytes()
    assert gold_a != gold_b
    strategy = json.loads((first / "seal/strategy-freeze.json").read_text(encoding="utf-8"))
    assert strategy["status"] == "FROZEN_AWAITING_PREDICTIONS"
    assert strategy["prediction_policy"]["gold_may_be_opened_only_after_prediction_artifact_seal"] is True
    assert strategy["gold_opened"] is False


def test_freeze_refuses_overlap_and_overwrite(tmp_path: Path) -> None:
    external, development = _write_fixture(tmp_path, "a")
    case = tmp_path / "case"
    seal = tmp_path / "seal"
    freeze(external, development, case, seal)
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        freeze(external, development, case, seal)

    overlap = tmp_path / "overlap.json"
    overlap.write_text(
        json.dumps({"pages": [{"official_document_id": "de_val_5"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="overlap"):
        freeze(external, overlap, tmp_path / "case-2", tmp_path / "seal-2")


def test_acceptance_contract_is_frozen_before_predictions(tmp_path: Path) -> None:
    external, development = _write_fixture(tmp_path, "a")
    freeze(
        external,
        development,
        tmp_path / "case",
        tmp_path / "seal",
        minimum_strict_span_recall=0.60,
        minimum_fuzzy_90_span_recall=0.65,
        maximum_wall_seconds=360,
        reference_candidate="v1.4",
        test_candidate="v1.8",
        noninferiority_margin=0.02,
    )
    strategy = json.loads((tmp_path / "seal/strategy-freeze.json").read_text(encoding="utf-8"))
    contract = strategy["acceptance_contract"]
    assert contract["frozen_before_predictions"] is True
    assert contract["minimum_strict_span_recall"] == 0.60
    assert contract["minimum_fuzzy_90_span_recall"] == 0.65
    assert contract["maximum_wall_seconds"] == 360
    assert contract["strict_span_noninferiority_margin"] == 0.02
    assert contract["cannot_promote_full_richtext"] is True


def test_prior_holdout_manifest_is_an_explicit_exclusion(tmp_path: Path) -> None:
    external, development = _write_fixture(tmp_path, "a")
    prior = tmp_path / "prior.json"
    prior.write_text(
        json.dumps({"pages": [{"official_document_id": "de_val_5"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="prior-holdout overlap"):
        freeze(
            external,
            development,
            tmp_path / "case",
            tmp_path / "seal",
            exclusion_manifests=[prior],
        )
