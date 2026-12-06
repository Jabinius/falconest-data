from __future__ import annotations

import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.compile_region_gold_reviews import normalize
from operations.tools.adjudicate_formula_multi_expert_reviews import compare as compare_formula_reviews
from operations.tools.adjudicate_formula_multi_expert_reviews import finalize as finalize_formula_reviews
from operations.tools.adjudicate_region_gold_reviews import compare as compare_region_reviews
from operations.tools.adjudicate_region_gold_reviews import finalize as finalize_region_reviews


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REVIEW_ROOT = PROJECT_ROOT / "operations/data/admin/human-gold-reviews"
COMPARISON_ROOT = PROJECT_ROOT / "operations/data/admin/human-gold-comparisons"
MAX_REVIEW_BYTES = 2 * 1024 * 1024

LANES: dict[str, dict[str, Any]] = {
    "formula": {
        "manifest": PROJECT_ROOT / "benchmarks/gold-candidates/composite-dev100-formula-blind-review-v1-20260804/manifest.json",
        "kind": "formula",
        "expected_items": 13,
    },
    "structure": {
        "manifest": PROJECT_ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json",
        "kind": "region",
        "expected_items": 40,
    },
    "image_semantics": {
        "manifest": PROJECT_ROOT / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json",
        "kind": "region",
        "expected_items": 20,
    },
}


class ReviewValidationError(ValueError):
    pass


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise ReviewValidationError("JSON 根必须是对象")
    return value


def _reviewer(value: Any) -> str:
    reviewer = str(value or "").strip()
    if not reviewer:
        raise ReviewValidationError("缺少审阅者标识")
    if len(reviewer) > 100:
        raise ReviewValidationError("审阅者标识过长")
    return reviewer


def _validate_formula(review: dict[str, Any], manifest_path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    if review.get("schema_version") != "falconest-formula-independent-review-1.0":
        raise ReviewValidationError("公式审阅 schema 不受支持")
    reviewer = _reviewer(review.get("reviewer"))
    if review.get("candidate_manifest_sha256") != _sha(manifest_path):
        raise ReviewValidationError("公式候选清单 SHA-256 不匹配")
    if review.get("source_sha256") != manifest.get("source_sha256"):
        raise ReviewValidationError("公式源文档 SHA-256 不匹配")
    expected = [str(item["job_id"]) for item in manifest.get("items", [])]
    rows = review.get("items")
    if not isinstance(rows, list):
        raise ReviewValidationError("公式审阅 items 必须是数组")
    actual: list[str] = []
    for item in rows:
        if not isinstance(item, dict):
            raise ReviewValidationError("公式审阅项必须是对象")
        job_id = str(item.get("job_id") or "")
        decision = str(item.get("decision") or "")
        transcription = str(item.get("transcription") or "").strip()
        if decision not in {"VERIFIED", "UNCERTAIN"} or not transcription:
            raise ReviewValidationError(f"公式审阅项不完整：{job_id}")
        actual.append(job_id)
    if actual != expected or len(set(actual)) != len(actual):
        raise ReviewValidationError("公式审阅项顺序、覆盖或唯一性不匹配")
    return {"reviewer": reviewer, "items": len(rows)}


def _validate_region(review: dict[str, Any], manifest_path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    if review.get("schema_version") != "1.0" or review.get("review_type") != "INDEPENDENT_REGION_GOLD_REVIEW":
        raise ReviewValidationError("区域审阅 schema/type 不受支持")
    reviewer = _reviewer(review.get("reviewer"))
    if review.get("candidate_sha256") != _sha(manifest_path):
        raise ReviewValidationError("区域候选清单 SHA-256 不匹配")
    if review.get("source_annotation_sha256") != manifest.get("source_annotation_sha256"):
        raise ReviewValidationError("区域源标注 SHA-256 不匹配")
    expected = [(str(item["id"]), str(item["axis"])) for item in manifest.get("items", [])]
    rows = review.get("items")
    if not isinstance(rows, list):
        raise ReviewValidationError("区域审阅 items 必须是数组")
    actual: list[tuple[str, str]] = []
    for item in rows:
        if not isinstance(item, dict):
            raise ReviewValidationError("区域审阅项必须是对象")
        item_id = str(item.get("id") or "")
        axis = str(item.get("axis") or "")
        decision = str(item.get("decision") or "")
        transcription = str(item.get("transcription") or "").strip()
        if decision not in {"VERIFIED", "UNCERTAIN"}:
            raise ReviewValidationError(f"区域审阅结论无效：{item_id}")
        if decision == "VERIFIED":
            try:
                normalize(axis, transcription)
            except (ValueError, json.JSONDecodeError) as error:
                raise ReviewValidationError(f"区域审阅内容无效：{item_id}: {error}") from error
        actual.append((item_id, axis))
    if actual != expected or len(set(actual)) != len(actual):
        raise ReviewValidationError("区域审阅项顺序、覆盖或唯一性不匹配")
    return {"reviewer": reviewer, "items": len(rows)}


def validate_submission(lane: str, payload: bytes) -> dict[str, Any]:
    config = LANES.get(lane)
    if config is None:
        raise ReviewValidationError("未知 Human Gold 队列")
    if not payload or len(payload) > MAX_REVIEW_BYTES:
        raise ReviewValidationError("审阅文件为空或超过 2 MiB")
    try:
        review = json.loads(payload.decode("utf-8-sig", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReviewValidationError(f"审阅文件不是严格 UTF-8 JSON：{error}") from error
    if not isinstance(review, dict):
        raise ReviewValidationError("审阅 JSON 根必须是对象")
    manifest_path = Path(config["manifest"])
    manifest = _read(manifest_path)
    if len(manifest.get("items", [])) != config["expected_items"]:
        raise ReviewValidationError("服务端候选清单项目数异常")
    validated = (
        _validate_formula(review, manifest_path, manifest)
        if config["kind"] == "formula"
        else _validate_region(review, manifest_path, manifest)
    )
    return {
        "lane": lane,
        "reviewer": validated["reviewer"],
        "items": validated["items"],
        "payload_sha256": _sha_bytes(payload),
        "manifest_sha256": _sha(manifest_path),
        "review": review,
    }


def store_submission(lane: str, payload: bytes) -> dict[str, Any]:
    validated = validate_submission(lane, payload)
    lane_root = REVIEW_ROOT / lane
    lane_root.mkdir(parents=True, exist_ok=True)
    existing = next(lane_root.glob(f"*-{validated['payload_sha256']}.json"), None)
    if existing is not None:
        return {**validated, "review": None, "stored_path": str(existing), "created": False}
    reviewer_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", validated["reviewer"]).strip("_") or "reviewer"
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = lane_root / f"{timestamp}-{reviewer_slug}-{validated['payload_sha256']}.json"
    target.write_bytes(payload)
    return {**validated, "review": None, "stored_path": str(target), "created": True}


def _latest_reviews(lane: str) -> dict[str, dict[str, Any]]:
    lane_root = REVIEW_ROOT / lane
    latest: dict[str, dict[str, Any]] = {}
    for path in sorted(lane_root.glob("*.json")) if lane_root.is_dir() else []:
        try:
            item = validate_submission(lane, path.read_bytes())
        except (OSError, ReviewValidationError):
            continue
        item["path"] = path
        item["mtime"] = path.stat().st_mtime
        key = item["reviewer"].casefold()
        if key not in latest or item["mtime"] > latest[key]["mtime"]:
            latest[key] = item
    return latest


def _comparison_directory(lane: str, comparison_id: str) -> Path:
    if lane not in LANES or not re.fullmatch(r"[A-Za-z0-9_-]+", comparison_id):
        raise ReviewValidationError("无效的比较标识")
    lane_root = (COMPARISON_ROOT / lane).resolve()
    target = (lane_root / comparison_id).resolve()
    if target.parent != lane_root:
        raise ReviewValidationError("比较路径越界")
    return target


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _finalize_exact_agreement(lane: str, report_path: Path) -> dict[str, Any]:
    report = _read(report_path)
    expected = int(report.get("counts", {}).get("items") or 0)
    if int(report.get("counts", {}).get("requires_adjudication") or 0) != 0:
        raise ReviewValidationError("存在分歧，不能按双人一致直接固化")
    items = list(report.get("agreed_items", []))
    if len(items) != expected or expected != LANES[lane]["expected_items"]:
        raise ReviewValidationError("双人一致项未覆盖完整队列")
    if lane == "formula":
        value = {
            "schema_version": "falconest-formula-human-gold-1.0",
            "status": "VERIFIED",
            "created_at": datetime.now(UTC).isoformat(),
            "agreement_report_sha256": _sha(report_path),
            "adjudication_sha256": None,
            "reviewers": report.get("reviewers", []),
            "counts": {"expected": expected, "verified": len(items), "unresolved": 0},
            "items": items,
            "unresolved_items": [],
            "human_verified": True,
            "score_eligible": True,
            "automatic_model_replacement_allowed": False,
            "claim_boundary": "Two distinct humans exactly agreed on the complete frozen 13-item development formula queue. This is development Gold, not holdout or universal accuracy proof.",
        }
    else:
        value = {
            "schema_version": "falconest-region-human-gold-1.0",
            "status": "VERIFIED",
            "created_at": datetime.now(UTC).isoformat(),
            "candidate_manifest": report.get("candidate_manifest"),
            "candidate_sha256": report.get("candidate_sha256"),
            "agreement_report_sha256": _sha(report_path),
            "adjudication_sha256": None,
            "reviewers": report.get("reviewers", []),
            "counts": {"expected": expected, "verified": len(items), "unresolved": 0},
            "items": items,
            "unresolved_items": [],
            "human_verified": True,
            "score_eligible": True,
            "holdout": False,
            "automatic_model_replacement_allowed": False,
            "claim_boundary": "Two distinct humans canonically agreed on the complete named development queue. This is development Gold, not holdout or universal accuracy proof.",
        }
    _write_json(report_path.parent / "human-gold.json", value)
    return value


def compare_submissions(lane: str, reviewer_a: str, reviewer_b: str) -> dict[str, Any]:
    config = LANES.get(lane)
    if config is None:
        raise ReviewValidationError("未知 Human Gold 队列")
    reviewer_a = _reviewer(reviewer_a)
    reviewer_b = _reviewer(reviewer_b)
    if reviewer_a.casefold() == reviewer_b.casefold():
        raise ReviewValidationError("两名独立审阅者必须不同")
    latest = _latest_reviews(lane)
    left = latest.get(reviewer_a.casefold())
    right = latest.get(reviewer_b.casefold())
    if left is None or right is None:
        raise ReviewValidationError("未找到两名指定审阅者的有效完整提交")
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    comparison_id = f"{timestamp}-{left['payload_sha256'][:12]}-{right['payload_sha256'][:12]}"
    output_root = _comparison_directory(lane, comparison_id)
    manifest = Path(config["manifest"])
    try:
        if config["kind"] == "formula":
            compare_formula_reviews(manifest, Path(left["path"]), Path(right["path"]), output_root)
        else:
            compare_region_reviews(manifest, Path(left["path"]), Path(right["path"]), output_root)
    except (ValueError, TypeError, FileExistsError) as error:
        raise ReviewValidationError(str(error)) from error
    report_path = output_root / "agreement-report.json"
    report = _read(report_path)
    pending = int(report.get("counts", {}).get("requires_adjudication") or 0)
    gold = _finalize_exact_agreement(lane, report_path) if pending == 0 else None
    return {
        "lane": lane,
        "comparison_id": comparison_id,
        "status": report.get("status"),
        "reviewers": report.get("reviewers", []),
        "counts": report.get("counts", {}),
        "human_gold_created": gold is not None,
        "human_verified_items": int(gold.get("counts", {}).get("verified") or 0) if gold else 0,
        "score_eligible_items": int(gold.get("counts", {}).get("verified") or 0) if gold else 0,
    }


def finalize_adjudication(lane: str, comparison_id: str, payload: bytes) -> dict[str, Any]:
    if not payload or len(payload) > MAX_REVIEW_BYTES:
        raise ReviewValidationError("裁决文件为空或超过 2 MiB")
    comparison = _comparison_directory(lane, comparison_id)
    report_path = comparison / "agreement-report.json"
    if not report_path.is_file():
        raise ReviewValidationError("比较报告不存在")
    output = comparison / "human-gold.json"
    if output.exists():
        existing = _read(output)
        return {"created": False, "gold": existing}
    comparison.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="adjudication-", suffix=".json", dir=comparison, delete=False) as handle:
            handle.write(payload)
            temporary_path = Path(handle.name)
        try:
            gold = (
                finalize_formula_reviews(report_path, temporary_path, output)
                if LANES[lane]["kind"] == "formula"
                else finalize_region_reviews(report_path, temporary_path, output)
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, FileExistsError) as error:
            raise ReviewValidationError(str(error)) from error
        stored = comparison / f"adjudication-{_sha_bytes(payload)}.json"
        temporary_path.replace(stored)
        temporary_path = None
        return {"created": True, "gold": gold, "adjudication_path": str(stored)}
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _latest_verified_gold(lane: str) -> dict[str, Any] | None:
    lane_root = COMPARISON_ROOT / lane
    candidates = sorted(lane_root.glob("*/human-gold.json"), key=lambda path: path.stat().st_mtime, reverse=True) if lane_root.is_dir() else []
    for path in candidates:
        try:
            gold = _read(path)
        except (OSError, ReviewValidationError, json.JSONDecodeError):
            continue
        counts = gold.get("counts", {})
        if (
            gold.get("status") == "VERIFIED"
            and gold.get("human_verified") is True
            and gold.get("score_eligible") is True
            and int(counts.get("expected") or 0) == LANES[lane]["expected_items"]
            and int(counts.get("verified") or 0) == LANES[lane]["expected_items"]
            and int(counts.get("unresolved") or 0) == 0
        ):
            return {"path": str(path), "sha256": _sha(path), "gold": gold}
    return None


def submission_status() -> dict[str, Any]:
    lanes = []
    for lane, config in LANES.items():
        lane_root = REVIEW_ROOT / lane
        valid: list[dict[str, Any]] = []
        invalid_files = 0
        for path in sorted(lane_root.glob("*.json")) if lane_root.is_dir() else []:
            try:
                item = validate_submission(lane, path.read_bytes())
                item["path"] = str(path)
                item["mtime"] = path.stat().st_mtime
                valid.append(item)
            except (OSError, ReviewValidationError):
                invalid_files += 1
        latest_by_reviewer = _latest_reviews(lane)
        reviewers = sorted(item["reviewer"] for item in latest_by_reviewer.values())
        verified_gold = _latest_verified_gold(lane)
        verified_items = config["expected_items"] if verified_gold else 0
        lanes.append(
            {
                "id": lane,
                "items": config["expected_items"],
                "valid_files": len(valid),
                "invalid_files": invalid_files,
                "distinct_reviewers": len(reviewers),
                "reviewers": reviewers,
                "ready_for_compare": len(reviewers) >= 2,
                "human_verified_items": verified_items,
                "score_eligible_items": verified_items,
                "gold": {"path": verified_gold["path"], "sha256": verified_gold["sha256"]} if verified_gold else None,
                "status": "HUMAN_GOLD_VERIFIED_DEVELOPMENT_ONLY" if verified_gold else ("READY_FOR_COMPARE" if len(reviewers) >= 2 else "AWAITING_TWO_DISTINCT_HUMAN_REVIEWERS"),
            }
        )
    verified_total = sum(item["human_verified_items"] for item in lanes)
    return {
        "schema_version": "falconest-human-gold-submission-status-1.0",
        "status": "HUMAN_GOLD_COMPLETE_DEVELOPMENT_ONLY" if verified_total == sum(item["items"] for item in lanes) else ("SUBMISSIONS_READY_FOR_COMPARE" if all(item["ready_for_compare"] for item in lanes) else "HUMAN_ACTION_REQUIRED"),
        "lanes": lanes,
        "total_items": sum(item["items"] for item in lanes),
        "human_verified_items": verified_total,
        "score_eligible_items": verified_total,
        "claim_boundary": "Validated uploads are human-review submissions, not Gold. Two distinct complete reviews only make a lane eligible for comparison; agreement/adjudication is still required before scoring.",
    }
