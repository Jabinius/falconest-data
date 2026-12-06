"""Small, stable payloads used by the operations console.

The research endpoints intentionally expose a lot of historical material.  The
console should not need that material to render its first screen, so this
module only reads the current registry, official scorecards and a bounded set
of job/worker rows.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmarks.research.official_sets import official_omnidocbench_sets
from pipeline.util import PROJECT_ROOT

from .services import (
    BENCHMARK_REPORTS,
    disk_snapshot,
    execution_profile_catalog,
    framework_catalog,
    gpu_snapshot,
    omnidoc_official_scorecard,
    read_json,
)


CONSOLE_SCHEMA_VERSION = "console-summary-v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)

_TOOL_KIND: dict[str, str] = {
    "mineru": "E2E",
    "docling": "E2E",
    "paddleocr-vl": "VLM",
    "opendataloader-pdf": "NATIVE",
    "native-pdf-object": "NATIVE",
    "native-pdf-layout": "NATIVE",
    "rapidocr": "OCR",
    "native-ocr-hybrid": "COMPOSED",
    "resilient-local-pdf": "COMPOSED",
    "composite-agent": "COMPOSED",
    "hybrid-workflow": "COMPOSED",
    "florence-2": "VLM-EXPERIMENT",
    "glm-ocr": "VLM-EXPERIMENT",
    "infinity-parser2-flash": "VLM-EXPERIMENT",
}

_TOOL_STRATEGY: dict[str, str] = {
    "mineru": "VLM + OCR + 布局 + 公式/表格流水线",
    "docling": "PDF 文本层 + 布局/表格解析",
    "paddleocr-vl": "视觉语言模型 OCR + 版面解析",
    "opendataloader-pdf": "CPU PDF 对象与文本抽取",
    "native-pdf-object": "原生 PDF 对象保真抽取",
    "native-pdf-layout": "原生文本层几何与版式",
    "rapidocr": "CPU 光栅 OCR",
    "native-ocr-hybrid": "原生文本优先，稀疏页 OCR 回退",
    "resilient-local-pdf": "容错组合：对象抽取 + 语义风险探针",
    "composite-agent": "多阶段解析器编排",
    "hybrid-workflow": "按页面风险路由专家解析器",
    "florence-2": "视觉模型图像/区域理解实验",
    "glm-ocr": "视觉模型文字识别实验",
    "infinity-parser2-flash": "端到端文档视觉模型实验",
}

_TOOL_BEST_FOR: dict[str, str] = {
    "mineru": "复杂图文、公式、表格和多栏 PDF",
    "docling": "Born-digital 文本层与结构化表格",
    "paddleocr-vl": "扫描页、文字和版面联合识别",
    "opendataloader-pdf": "CPU 环境下的可编辑文本抽取",
    "native-pdf-object": "文字层完整且需要低损失保真",
    "native-pdf-layout": "保留文字坐标、版式和可追溯几何",
    "rapidocr": "低资源扫描 OCR 候选",
    "native-ocr-hybrid": "混合教材：原生页与扫描页并存",
    "resilient-local-pdf": "解析失败或缺页的安全回退",
    "composite-agent": "实验性多解析器组合",
    "hybrid-workflow": "按页面类型分流的研究流水线",
    "florence-2": "图片区域文字/语义研究",
    "glm-ocr": "图片区域可见文字研究",
    "infinity-parser2-flash": "端到端结构化输出研究",
}

_TOOL_LIMIT: dict[str, str] = {
    "mineru": "GPU 依赖较高；仍需以官方评测确认公式、表格和阅读顺序",
    "docling": "复杂扫描、公式和图像语义不是强项",
    "paddleocr-vl": "依赖离线 Docker/GPU；不是完整语义解析器",
    "opendataloader-pdf": "不做 OCR、公式识别或图表语义",
    "native-pdf-object": "扫描页、公式和布局语义需要其他解析器",
    "native-pdf-layout": "不解释公式、表格、图片语义或空文本层页面",
    "rapidocr": "不保证 LaTeX、表格拓扑、阅读顺序和图片语义",
    "native-ocr-hybrid": "候选路由未取得正式 holdout 资格",
    "resilient-local-pdf": "语义探针和补写仍需独立评分",
    "composite-agent": "组合仲裁尚未形成统一正式证据",
    "hybrid-workflow": "专家结果目前只保留证据，不自动融合",
    "florence-2": "实验样本少，未通过晋级门禁",
    "glm-ocr": "仅文字识别实验，不提供完整版面/图表语义",
    "infinity-parser2-flash": "候选版本尚未完成完整开发集与 holdout",
}


def _relative(path: str | Path | None) -> str | None:
    if not path:
        return None
    candidate = Path(str(path))
    try:
        return candidate.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except (OSError, ValueError):
        return candidate.as_posix()


def _compact_job(job: dict[str, Any]) -> dict[str, Any]:
    return {
        key: job.get(key)
        for key in (
            "id",
            "file_name",
            "status",
            "progress_stage",
            "progress_percent",
            "framework",
            "framework_version",
            "mode",
            "created_at",
            "finished_at",
            "error",
        )
        if job.get(key) is not None
    }


def _lineage_for(path: Path, report: dict[str, Any]) -> str:
    text = " ".join(
        str(value).lower()
        for value in (path.name, report.get("conversion_experiment"), report.get("candidate"))
    )
    return "local_pipeline" if "falconest" in text or "composite" in text else "public_tool"


def _candidate_name(path: Path, report: dict[str, Any]) -> str:
    candidate = report.get("candidate")
    if isinstance(candidate, dict):
        value = candidate.get("name") or candidate.get("framework")
        if value:
            return str(value)
    name = path.stem
    name = re.sub(r"^omnidocbench-", "", name, flags=re.IGNORECASE)
    name = re.sub(r"-official(?:-[0-9]{8})?.*$", "", name)
    return name or path.stem


def compact_official_results(limit: int = 12) -> list[dict[str, Any]]:
    """Read only official OmniDocBench scorecards, never page-level arrays."""

    rows: list[dict[str, Any]] = []
    if not BENCHMARK_REPORTS.exists():
        return rows
    paths = sorted(
        BENCHMARK_REPORTS.glob("*official*.json"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for path in paths:
        report = read_json(path, {})
        if not isinstance(report, dict) or not report.get("official_summary"):
            continue
        benchmark = report.get("benchmark")
        if not isinstance(benchmark, dict) or benchmark.get("name") != "opendatalab/OmniDocBench":
            continue
        evaluator = report.get("evaluator")
        evaluator = evaluator if isinstance(evaluator, dict) else {}
        inventory = report.get("prediction_inventory")
        inventory = inventory if isinstance(inventory, dict) else {}
        ground_truth = benchmark.get("ground_truth") or report.get("ground_truth_path")
        scorecard = omnidoc_official_scorecard(report)
        normalized_ground_truth = str(ground_truth or "").replace("\\", "/")
        official_annotation = (
            "benchmarks/external/omnidocbench-v1.7/" in normalized_ground_truth
            or "benchmarks/holdout/omnidocbench-round1-" in normalized_ground_truth
        )
        rows.append(
            {
                "id": path.stem,
                "lineage": _lineage_for(path, report),
                "candidate": _candidate_name(path, report),
                "framework": report.get("framework") or _candidate_name(path, report),
                "version": report.get("version"),
                "split": benchmark.get("split", "unknown"),
                "page_count": int(benchmark.get("page_count") or 0),
                "ground_truth_path": _relative(ground_truth),
                "ground_truth_sha256": benchmark.get("ground_truth_sha256"),
                "evaluator_digest": evaluator.get("image"),
                "evaluator_config_sha256": evaluator.get("config_sha256"),
                "metrics": {
                    "text_edit_dist": round(1.0 - scorecard["text_accuracy"], 6),
                    "formula_cdm": round(scorecard["formula_cdm"], 4),
                    "table_teds": round(scorecard["table_teds"], 4),
                    "reading_order_edit_dist": round(1.0 - scorecard["reading_order_accuracy"], 6),
                    "overall": round(scorecard["overall"], 4),
                },
                "prediction_complete": (
                    int(inventory.get("present_count") or 0)
                    == int(inventory.get("expected_count") or 0)
                    and not inventory.get("missing")
                ),
                "network": evaluator.get("network"),
                "report_path": _relative(path),
                "formal_comparison_allowed": bool(
                    official_annotation
                    and evaluator.get("exit_code", 0) == 0
                    and evaluator.get("network") == "none"
                ),
            }
        )
        if len(rows) >= limit:
            break
    return rows


def _model_rows(framework: dict[str, Any]) -> list[dict[str, Any]]:
    rows = framework.get("models")
    if isinstance(rows, list):
        return [item for item in rows if isinstance(item, dict)]
    model = framework.get("model")
    return [model] if isinstance(model, dict) else []


def _short_limit(framework: dict[str, Any], name: str) -> str:
    value = (
        framework.get("compatibility_note")
        or framework.get("claim_boundary")
        or framework.get("capability_boundary")
        or _TOOL_LIMIT.get(name, "尚无简明能力边界")
    )
    return str(value).replace("\n", " ")[:180]


def _compact_tools() -> dict[str, Any]:
    frameworks = framework_catalog()
    profiles = execution_profile_catalog()
    items: list[dict[str, Any]] = []
    for framework in frameworks:
        name = str(framework.get("name") or "unknown")
        status = str(framework.get("status") or "unknown").lower()
        local_ready = bool(framework.get("offline")) and bool(framework.get("runtime_exists"))
        model_rows = _model_rows(framework)
        model_names = [str(item.get("name")) for item in model_rows if item.get("name")]
        revisions = [str(item.get("revision")) for item in model_rows if item.get("revision")]
        runtime = framework.get("runtime") if isinstance(framework.get("runtime"), dict) else {}
        hardware = framework.get("hardware") if isinstance(framework.get("hardware"), dict) else {}
        kind = _TOOL_KIND.get(name, "OTHER")
        items.append(
            {
                "id": name,
                "name": name,
                "version": framework.get("current"),
                "kind": kind,
                "status": status,
                "mode": framework.get("default_mode"),
                "local": local_ready,
                "doctor": "PASS" if local_ready else "WARN",
                "recommended": any(
                    item.get("recommended") and item.get("framework") == name
                    for item in profiles
                ),
                "strategy": _TOOL_STRATEGY.get(name, "注册工具"),
                "model": ", ".join(model_names) if model_names else "无独立模型（规则/对象解析）",
                "model_revision": ", ".join(revisions[:2]),
                "runtime": str(runtime.get("kind") or "local"),
                "device": str(runtime.get("device") or hardware.get("gpu") or "CPU/GPU 取决于模式"),
                "best_for": _TOOL_BEST_FOR.get(name, "通用 PDF 解析"),
                "limitations": _short_limit(framework, name),
                "inputs": framework.get("inputs", [])[:4],
                "outputs": framework.get("outputs", [])[:4],
            }
        )
    order = {"stable": 0, "candidate": 1}
    items.sort(key=lambda item: (order.get(item["status"], 2), item["name"]))
    stable = [item for item in items if item["status"] in {"stable", "ready", "production"}]
    candidates = [item for item in items if item["status"].startswith("candidate")]
    experimental = len(items) - len(stable) - len(candidates)
    return {
        "production_count": len(stable),
        "candidate_count": len(candidates),
        "ready_count": sum(item["doctor"] == "PASS" for item in stable),
        "experimental_count": max(0, experimental),
        "items": items[:20],
    }


def console_summary_payload(
    jobs: list[dict[str, Any]],
    workers: list[dict[str, Any]],
    *,
    mysql: bool,
    oss: bool,
    runner_alive: bool,
) -> dict[str, Any]:
    terminal = [item for item in jobs if item.get("status") in {"SUCCEEDED", "NEEDS_REVIEW", "FAILED"}]
    successful = [item for item in terminal if item.get("status") == "SUCCEEDED"]
    results = compact_official_results()
    sets = official_omnidocbench_sets()
    textbook = {
        "id": "linear-algebra-strang-5e",
        "status": "exploratory_reference",
        "formal_comparison_allowed": False,
        "ground_truth_path": "benchmarks/gold-candidates/linear-algebra-strang-5e-source-ground-truth-v1.json",
        "reason": "source_derived_reference_not_official_annotation",
    }
    evaluation_status = "PASS" if results else "WARN"
    gates = [
        {"id": "official_ground_truth", "status": "PASS" if sets else "FAIL"},
        {"id": "official_evaluator", "status": "PASS" if any(row.get("evaluator_digest") for row in results) else "WARN"},
        {"id": "prediction_inventory", "status": "PASS" if results and all(row["prediction_complete"] for row in results) else "WARN"},
        {"id": "lineage_separation", "status": "PASS" if all(row["lineage"] in {"public_tool", "local_pipeline"} for row in results) else "WARN"},
        {"id": "textbook_exclusion", "status": "PASS"},
    ]
    version_check = read_json(BENCHMARK_REPORTS / "framework-version-check.json", {})
    version_check = version_check if isinstance(version_check, dict) else {}
    return {
        "schema_version": CONSOLE_SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "run": {
            "mode": "hybrid" if mysql else "local",
            "counts": {
                "jobs": len(jobs),
                "running": sum(item.get("status") == "RUNNING" for item in jobs),
                "queued": sum(item.get("status") == "QUEUED" for item in jobs),
                "failed": sum(item.get("status") == "FAILED" for item in jobs),
            },
            "success_rate": round(len(successful) / max(len(terminal), 1) * 100, 1),
            "runner_alive": runner_alive,
            "recent_jobs": [_compact_job(item) for item in jobs[:8]],
        },
        "tools": _compact_tools(),
        "evaluation": {
            "status": evaluation_status,
            "official_sets": [
                {
                    "id": item["id"],
                    "split": item["split"],
                    "page_count": item["page_count"],
                    "annotation_path": item["annotation_path"],
                    "annotation_sha256": item["annotation_sha256"],
                    "official_ground_truth": item["official_ground_truth"],
                    "formal_comparison_allowed": item["formal_comparison_allowed"],
                    "official_leaderboard_claim_allowed": item["official_leaderboard_claim_allowed"],
                }
                for item in sets
            ],
            "results": results,
            "gates": gates,
            "textbook_reference": textbook,
        },
        "system": {
            "workers": [
                {
                    "worker_id": item.get("worker_id"),
                    "status": item.get("status"),
                    "online": bool(item.get("online")),
                    "current_job_id": item.get("current_job_id"),
                    "worker_version": item.get("worker_version"),
                }
                for item in workers[:12]
            ],
            "connections": {"mysql": mysql, "oss": oss},
            "gpu": gpu_snapshot(),
            "disk": disk_snapshot(),
            "api": {"status": "PASS", "mode": "local", "protocol": "3.0.1"},
            "upgrade": {
                "available": bool(version_check and version_check.get("candidates")),
                "automatic_promotion": False,
                "report_path": "benchmarks/reports/framework-version-check.json",
            },
        },
        "documents": [
            {"id": "run", "title": "运行说明", "url": "/api/v1/docs/run"},
            {"id": "tools", "title": "工具说明", "url": "/api/v1/docs/tools"},
            {"id": "evaluation", "title": "评测说明", "url": "/api/v1/docs/evaluation"},
            {"id": "system", "title": "系统说明", "url": "/api/v1/docs/system"},
            {"id": "api-migration", "title": "管理 API 迁移", "url": "/api/v1/docs/api-migration"},
        ],
    }
