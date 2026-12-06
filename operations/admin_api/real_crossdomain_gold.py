from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
QUEUE_ROOT = PROJECT_ROOT / "benchmarks/gold-candidates/real-crossdomain-human-gold-v1-20260806"
MANIFEST_PATH = QUEUE_ROOT / "manifest.json"
REVIEW_ROOT = PROJECT_ROOT / "operations/data/admin/human-gold-reviews"
COMPARISON_ROOT = PROJECT_ROOT / "operations/data/admin/human-gold-comparisons"
LANE = "real_crossdomain"
MAX_REVIEW_BYTES = 2 * 1024 * 1024
CONTRACT_FIELDS = (
    "visible_text",
    "reading_order",
    "rtl_notes",
    "formulas_latex",
    "tables_markdown",
    "images",
    "layout_notes",
)
LIST_FIELDS = {"reading_order", "formulas_latex", "tables_markdown", "images"}


class ReviewValidationError(ValueError):
    pass


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReviewValidationError(f"无法读取 JSON：{error}") from error
    if not isinstance(value, dict):
        raise ReviewValidationError("JSON 根必须是对象")
    return value


def _manifest() -> tuple[dict[str, Any], list[str], str]:
    manifest = _read(MANIFEST_PATH)
    if manifest.get("status") != "AWAITING_TWO_INDEPENDENT_REVIEWERS":
        raise ReviewValidationError("真实跨域队列状态不是待双人审阅")
    items = manifest.get("items")
    if not isinstance(items, list) or len(items) != 24:
        raise ReviewValidationError("真实跨域队列必须固定为24项")
    expected = [str(item.get("id") or "") for item in items]
    if not all(expected) or len(set(expected)) != len(expected):
        raise ReviewValidationError("真实跨域清单项目ID无效")
    return manifest, expected, _sha(MANIFEST_PATH)


def _reviewer(value: Any) -> str:
    result = str(value or "").strip()
    if not result:
        raise ReviewValidationError("缺少审阅者身份")
    if len(result) > 100:
        raise ReviewValidationError("审阅者身份过长")
    return result


def _validate_contract(value: Any, item_id: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(CONTRACT_FIELDS):
        raise ReviewValidationError(f"{item_id} 的 review_contract 字段不完整")
    for field in CONTRACT_FIELDS:
        field_value = value[field]
        if field in LIST_FIELDS:
            if not isinstance(field_value, list):
                raise ReviewValidationError(f"{item_id} 的 {field} 必须是数组")
        elif not isinstance(field_value, str):
            raise ReviewValidationError(f"{item_id} 的 {field} 必须是字符串")
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if "\ufffd" in serialized:
        raise ReviewValidationError(f"{item_id} 含 Unicode 替换字符")
    return value


def _validate_items(rows: Any, expected: list[str]) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ReviewValidationError("审阅项目必须完整覆盖24项")
    actual: list[str] = []
    normalized: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ReviewValidationError("审阅项目必须是对象")
        if set(row) != {"id", "review_contract"}:
            raise ReviewValidationError("审阅项目包含不受支持的额外字段")
        item_id = str(row.get("id") or "")
        if not item_id:
            raise ReviewValidationError("审阅项目缺少ID")
        actual.append(item_id)
        normalized.append({"id": item_id, "review_contract": _validate_contract(row.get("review_contract"), item_id)})
    if actual != expected or len(set(actual)) != len(actual):
        raise ReviewValidationError("审阅项目顺序、覆盖或唯一性不匹配")
    return normalized


def validate_submission(payload: bytes) -> dict[str, Any]:
    if not payload or len(payload) > MAX_REVIEW_BYTES:
        raise ReviewValidationError("审阅文件为空或超过2 MiB")
    try:
        review = json.loads(payload.decode("utf-8-sig", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReviewValidationError(f"审阅文件不是严格UTF-8 JSON：{error}") from error
    if not isinstance(review, dict) or review.get("schema_version") != "real-crossdomain-human-gold-review-submission-1.0":
        raise ReviewValidationError("真实跨域审阅 schema 不受支持")
    if set(review) != {"schema_version", "queue_manifest_sha256", "reviewer_id", "independent", "items"}:
        raise ReviewValidationError("审阅提交包含不受支持的额外字段")
    if review.get("independent") is not True:
        raise ReviewValidationError("提交必须标记为独立审阅")
    manifest, expected, manifest_sha = _manifest()
    if review.get("queue_manifest_sha256") != manifest_sha:
        raise ReviewValidationError("真实跨域清单 SHA-256 不匹配")
    reviewer = _reviewer(review.get("reviewer_id"))
    items = _validate_items(review.get("items"), expected)
    return {
        "lane": LANE,
        "reviewer": reviewer,
        "items": len(items),
        "payload_sha256": _sha_bytes(payload),
        "manifest_sha256": manifest_sha,
        "manifest": manifest,
        "review": {"schema_version": review["schema_version"], "reviewer_id": reviewer, "items": items},
    }


def store_submission(payload: bytes) -> dict[str, Any]:
    validated = validate_submission(payload)
    lane_root = REVIEW_ROOT / LANE
    lane_root.mkdir(parents=True, exist_ok=True)
    existing = next(lane_root.glob(f"*-{validated['payload_sha256']}.json"), None)
    if existing is not None:
        return {**validated, "review": None, "stored_path": str(existing), "created": False}
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", validated["reviewer"]).strip("_") or "reviewer"
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = lane_root / f"{timestamp}-{slug}-{validated['payload_sha256']}.json"
    target.write_bytes(payload)
    return {**validated, "review": None, "stored_path": str(target), "created": True}


def _latest() -> dict[str, dict[str, Any]]:
    lane_root = REVIEW_ROOT / LANE
    latest: dict[str, dict[str, Any]] = {}
    for path in sorted(lane_root.glob("*.json")) if lane_root.is_dir() else []:
        try:
            item = validate_submission(path.read_bytes())
        except (OSError, ReviewValidationError):
            continue
        item["path"] = path
        item["mtime"] = path.stat().st_mtime
        key = item["reviewer"].casefold()
        if key not in latest or item["mtime"] > latest[key]["mtime"]:
            latest[key] = item
    return latest


def _comparison_dir(comparison_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", comparison_id):
        raise ReviewValidationError("无效的比较标识")
    root = (COMPARISON_ROOT / LANE).resolve()
    target = (root / comparison_id).resolve()
    if target.parent != root:
        raise ReviewValidationError("比较路径越界")
    return target


def _write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _gold_from_items(items: list[dict[str, Any]], report_sha: str, reviewers: list[str], adjudication_sha: str | None = None) -> dict[str, Any]:
    value = {
        "schema_version": "falconest-real-crossdomain-human-gold-1.0",
        "status": "VERIFIED",
        "created_at": datetime.now(UTC).isoformat(),
        "queue_manifest_sha256": _sha(MANIFEST_PATH),
        "agreement_report_sha256": report_sha,
        "adjudication_sha256": adjudication_sha,
        "reviewers": reviewers,
        "counts": {"expected": 24, "verified": 24, "unresolved": 0},
        "items": items,
        "human_verified": True,
        "score_eligible": True,
        "holdout": False,
        "automatic_model_replacement_allowed": False,
        "claim_boundary": "This is development Gold from two independent human reviews or a distinct third-person adjudication. It is not holdout or universal accuracy proof.",
    }
    return value


def compare_submissions(reviewer_a: str, reviewer_b: str) -> dict[str, Any]:
    reviewer_a = _reviewer(reviewer_a)
    reviewer_b = _reviewer(reviewer_b)
    if reviewer_a.casefold() == reviewer_b.casefold():
        raise ReviewValidationError("两名独立审阅者必须不同")
    latest = _latest()
    left, right = latest.get(reviewer_a.casefold()), latest.get(reviewer_b.casefold())
    if left is None or right is None:
        raise ReviewValidationError("未找到两名指定审阅者的有效完整提交")
    _, expected, manifest_sha = _manifest()
    agreed: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for left_item, right_item in zip(left["review"]["items"], right["review"]["items"], strict=True):
        if left_item["review_contract"] == right_item["review_contract"]:
            agreed.append(left_item)
        else:
            pending.append({"id": left_item["id"], "reviewer_a": left_item["review_contract"], "reviewer_b": right_item["review_contract"]})
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    comparison_id = f"{timestamp}-{left['payload_sha256'][:12]}-{right['payload_sha256'][:12]}"
    root = _comparison_dir(comparison_id)
    report = {
        "schema_version": "falconest-real-crossdomain-agreement-1.0",
        "status": "AGREED" if not pending else "AWAITING_THIRD_REVIEWER",
        "queue_manifest_sha256": manifest_sha,
        "reviewers": [reviewer_a, reviewer_b],
        "counts": {"items": len(expected), "agreed": len(agreed), "requires_adjudication": len(pending)},
        "agreed_items": agreed,
        "pending_items": pending,
        "claim_boundary": "Comparison is not Gold while any item requires adjudication.",
    }
    report_path = root / "agreement-report.json"
    _write(report_path, report)
    gold = None
    if not pending:
        gold = _gold_from_items(agreed, _sha(report_path), [reviewer_a, reviewer_b])
        _write(root / "human-gold.json", gold)
    elif pending:
        _write(root / "adjudication.json", {"schema_version": "real-crossdomain-human-gold-adjudication-1.0", "comparison_id": comparison_id, "queue_manifest_sha256": manifest_sha, "reviewer_id": "", "items": [{"id": item["id"], "review_contract": {field: ([] if field in LIST_FIELDS else "") for field in CONTRACT_FIELDS}} for item in pending]})
    return {
        "lane": LANE,
        "comparison_id": comparison_id,
        "status": report["status"],
        "reviewers": [reviewer_a, reviewer_b],
        "counts": report["counts"],
        "human_gold_created": gold is not None,
        "human_verified_items": 24 if gold else 0,
        "score_eligible_items": 24 if gold else 0,
    }


def finalize_adjudication(comparison_id: str, payload: bytes) -> dict[str, Any]:
    if not payload or len(payload) > MAX_REVIEW_BYTES:
        raise ReviewValidationError("裁决文件为空或超过2 MiB")
    root = _comparison_dir(comparison_id)
    report_path = root / "agreement-report.json"
    report = _read(report_path)
    if report.get("status") != "AWAITING_THIRD_REVIEWER":
        raise ReviewValidationError("该比较没有待裁决分歧")
    try:
        value = json.loads(payload.decode("utf-8-sig", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReviewValidationError(f"裁决文件不是严格UTF-8 JSON：{error}") from error
    if not isinstance(value, dict) or value.get("schema_version") != "real-crossdomain-human-gold-adjudication-1.0":
        raise ReviewValidationError("真实跨域裁决 schema 不受支持")
    adjudicator = _reviewer(value.get("reviewer_id"))
    if adjudicator.casefold() in {str(x).casefold() for x in report.get("reviewers", [])}:
        raise ReviewValidationError("第三人裁决者必须与两名初审者不同")
    if value.get("comparison_id") != comparison_id or value.get("queue_manifest_sha256") != _sha(MANIFEST_PATH):
        raise ReviewValidationError("裁决比较ID或队列SHA不匹配")
    expected_pending = [str(item["id"]) for item in report.get("pending_items", [])]
    rows = _validate_items(value.get("items"), expected_pending)
    agreed_by_id = {str(item["id"]): item for item in report.get("agreed_items", [])}
    pending_by_id = {str(item["id"]): item for item in rows}
    _, expected, _ = _manifest()
    items = [{"id": item_id, "review_contract": (agreed_by_id[item_id]["review_contract"] if item_id in agreed_by_id else pending_by_id[item_id]["review_contract"])} for item_id in expected]
    stored = root / f"adjudication-{_sha_bytes(payload)}.json"
    stored.write_bytes(payload)
    gold = _gold_from_items(items, _sha(report_path), [*report.get("reviewers", []), adjudicator], _sha(stored))
    _write(root / "human-gold.json", gold)
    return {"created": True, "gold": gold, "adjudication_path": str(stored)}


def status() -> dict[str, Any]:
    _, expected, manifest_sha = _manifest()
    latest = _latest()
    gold_paths = sorted((COMPARISON_ROOT / LANE).glob("*/human-gold.json"), key=lambda p: p.stat().st_mtime, reverse=True) if (COMPARISON_ROOT / LANE).is_dir() else []
    verified = None
    for path in gold_paths:
        try:
            value = _read(path)
        except ReviewValidationError:
            continue
        if value.get("status") == "VERIFIED" and value.get("queue_manifest_sha256") == manifest_sha and value.get("score_eligible") is True:
            verified = {"path": str(path), "sha256": _sha(path)}
            break
    lane_status = "HUMAN_GOLD_VERIFIED_DEVELOPMENT_ONLY" if verified else ("READY_FOR_COMPARE" if len(latest) >= 2 else "AWAITING_TWO_DISTINCT_HUMAN_REVIEWERS")
    return {
        "schema_version": "falconest-real-crossdomain-human-gold-status-1.0",
        "status": lane_status,
        "lane": LANE,
        "items": len(expected),
        "valid_files": len(latest),
        "distinct_reviewers": len(latest),
        "reviewers": sorted(latest),
        "human_verified_items": 24 if verified else 0,
        "score_eligible_items": 24 if verified else 0,
        "manifest_sha256": manifest_sha,
        "gold": verified,
        "holdout": False,
        "claim_boundary": "Uploads are not Gold; two complete distinct submissions require exact agreement or a distinct third-person adjudication before development scoring.",
    }


def artifact(comparison_id: str, name: str) -> Path:
    names = {"agreement": "agreement-report.json", "adjudication": "adjudication.json", "gold": "human-gold.json"}
    if name not in names:
        raise ReviewValidationError("未知真实跨域比较产物")
    path = _comparison_dir(comparison_id) / names[name]
    if not path.is_file():
        raise ReviewValidationError("真实跨域比较产物不存在")
    return path
