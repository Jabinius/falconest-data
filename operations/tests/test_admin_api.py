from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import operations.admin_api.app as admin
import operations.admin_api.services as services
from operations.admin_api.store import LocalJobStore


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    store = LocalJobStore(tmp_path / "admin.sqlite3")
    monkeypatch.setattr(admin, "STORE", store)
    monkeypatch.setattr(admin, "INPUT_ROOT", tmp_path / "input")
    monkeypatch.setattr(admin, "RUNS_ROOT", tmp_path / "runs")
    return TestClient(admin.app)


def test_health_and_console_summary(client: TestClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    response = client.get("/api/v1/console/summary")
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "console-summary-v1"
    assert set(payload) == {"schema_version", "generated_at", "run", "tools", "evaluation", "system", "documents"}
    assert len(response.content) <= 64 * 1024


def test_official_sets_are_in_summary_and_research_api_is_removed(client: TestClient) -> None:
    response = client.get("/api/v1/console/summary")
    assert response.status_code == 200
    payload = response.json()
    by_split = {item["split"]: item for item in payload["evaluation"]["official_sets"]}
    assert by_split["full"]["official_ground_truth"] is True
    assert by_split["dev"]["formal_comparison_allowed"] is True
    assert client.get("/api/v1/research/official-evaluation-sets").status_code == 404


def test_legacy_management_routes_are_removed(client: TestClient) -> None:
    for path in (
        "/api/v1/overview",
        "/api/v1/benchmarks",
        "/api/v1/evaluations",
        "/api/v1/validation",
        "/api/v1/upgrades",
        "/api/v1/settings",
        "/api/v1/rankings/top20",
        "/api/v1/frameworks",
        "/api/v1/runtime/tools",
    ):
        assert client.get(path).status_code == 404


def test_console_docs_are_allowlisted(client: TestClient) -> None:
    listing = client.get("/api/v1/docs")
    assert listing.status_code == 200
    assert {item["id"] for item in listing.json()["items"]} >= {"run", "tools", "evaluation", "system", "api-migration"}
    assert client.get("/api/v1/docs/evaluation").status_code == 200
    assert client.get("/api/v1/docs/../../services.py").status_code == 404


def test_tool_summary_explains_layer_model_and_boundary(client: TestClient) -> None:
    payload = client.get("/api/v1/console/summary").json()["tools"]
    assert payload["production_count"] == 3
    assert payload["candidate_count"] >= 1
    assert {"kind", "strategy", "model", "best_for", "limitations"} <= set(payload["items"][0])
    assert any(item["kind"] == "E2E" for item in payload["items"])
    assert any(item["kind"] == "NATIVE" for item in payload["items"])


@pytest.mark.skip(reason="human-review pages are offline tools, not production API routes")
def test_region_gold_review_page_is_served_with_strict_boundary(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/research/region-gold-review")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "INDEPENDENT_REGION_GOLD_REVIEW" in response.text
    assert "不是 holdout" in response.text
    assert "不会自动晋级任何工具" in response.text

    structure_response = client.get("/api/v1/research/structure-gold-review")
    assert structure_response.status_code == 200
    assert structure_response.headers["content-type"].startswith("text/html")
    assert "structure-candidates-40-20260805.json" in structure_response.text
    assert "至少两名不同审阅者一致" in structure_response.text
    assert "不是 holdout" in structure_response.text

    image_response = client.get("/api/v1/research/image-semantics-gold-review")
    assert image_response.status_code == 200
    assert image_response.text.count("data:image/jpeg;base64,") == 20
    assert "不是 holdout" in image_response.text

    center_response = client.get("/api/v1/research/human-gold-review-center")
    assert center_response.status_code == 200
    assert "当前 0/73 已核验，0 项可计分" in center_response.text
    assert "禁止模型投票替代人工" in center_response.text


@pytest.mark.skip(reason="human-review pages are offline tools, not production API routes")
def test_composite_formula_blind_review_hides_candidate_sources(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/research/composite-formula-blind-review")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text.count("data:image/png;base64,") == 13
    assert "两位审核者必须独立导出" in response.text
    assert "paddleocr_vl_1_6" not in response.text
    assert "unimernet_small" not in response.text
    assert "pp_formulanet_plus_m" not in response.text


@pytest.mark.skip(reason="deep benchmark payload moved to offline report services")
def test_benchmark_metrics_expose_reference_runs(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    benchmark_runs = tmp_path / "benchmarks" / "runs"
    report_dir = benchmark_runs / "suite-1" / "reports" / "case-a"
    report_dir.mkdir(parents=True)
    run_dir = benchmark_runs / "suite-1" / "case-a-mineru"
    run_dir.mkdir()
    (run_dir / "run.json").write_text(
        '{"elapsed_seconds":12.5,"started_at":"2026-07-28T00:00:00Z"}',
        encoding="utf-8",
    )
    (report_dir / "comparison.json").write_text(
        """
        {
          "source_sha256": "abc",
          "gold_path": "gold.json",
          "runs": [{
            "run_id": "case-a-mineru",
            "framework": "mineru",
            "version": "3.4.4",
            "mode": "hybrid-high",
            "status": "COMPLETED",
            "metrics": {"natural_language_review_rate": 0.25},
            "summary": {"pass": 10, "warn": 2, "fail": 0},
            "gold": {
              "text": {"cer": 0.1, "wer": 0.2},
              "formulas": {"exact_rate": 1.0},
              "tables": {"cell_exact_rate": 1.0},
              "images": {"required_fact_recall": 0.9}
            }
          }]
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_RUNS", benchmark_runs)
    monkeypatch.setattr(
        services,
        "BENCHMARK_REPORTS",
        tmp_path / "benchmarks" / "reports",
    )

    response = client.get("/api/v1/benchmarks")
    assert response.status_code == 200
    payload = response.json()
    assert payload["coverage"] == {
        "suites": 1,
        "cases": 1,
        "profiles": 1,
        "runs": 1,
        "reference_runs": 1,
    }
    run = payload["items"][0]["runs"][0]
    assert run["elapsed_seconds"] == 12.5
    assert run["reference_metrics"]["formulas"]["exact_rate"] == 1.0
    assert run["ground_truth_path"] == "gold.json"


def test_benchmark_research_exposes_olmocr_fact_metrics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "olmocr-dev-tool.json").write_text(
        """
        {
          "benchmark": {
            "name": "allenai/olmOCR-bench",
            "dataset_revision": "fixed",
            "split": "dev"
          },
          "conversion_profile": {
            "framework": "tool",
            "version": "1.0",
            "mode": "accurate"
          },
          "evaluator": {"upstream_commit": "abc"},
          "summary": {
            "expected_pages": 14,
            "present_pages": 14,
            "missing_page_count": 0,
            "invalid_utf8_page_count": 0,
            "total_tests": 10,
            "passed": 7,
            "failed": 3,
            "score": 0.7,
            "by_test_type": {
              "math": {"total": 2, "passed": 1, "failed": 1, "score": 0.5}
            }
          }
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()
    assert len(payload["fact_benchmarks"]) == 1
    fact = payload["fact_benchmarks"][0]
    assert fact["framework"] == "tool"
    assert fact["summary"]["score"] == 0.7
    assert fact["summary"]["by_test_type"]["math"]["passed"] == 1


def test_benchmark_research_retains_incomplete_fact_report_outside_ranking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "olmocr-dev-incomplete.json").write_text(
        """
        {
          "benchmark": {"name": "allenai/olmOCR-bench", "split": "dev"},
          "conversion_profile": {
            "framework": "candidate",
            "version": "1",
            "mode": "diagnostic"
          },
          "summary": {
            "expected_pages": 14,
            "present_pages": 14,
            "missing_page_count": 0,
            "invalid_utf8_page_count": 0,
            "evaluation_error_count": 48,
            "total_tests": 191,
            "passed": 103,
            "failed": 88,
            "score": 0.5392
          }
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()

    assert payload["fact_benchmarks"] == []
    assert len(payload["fact_benchmarks_incomplete"]) == 1
    incomplete = payload["fact_benchmarks_incomplete"][0]
    assert incomplete["blockers"]["evaluation_error_count"] == 48
    assert incomplete["comparable"] is False
    assert "not included" in incomplete["claim_boundary"]


def test_benchmark_research_exposes_olmocr_comparison_without_calling_it_a_score(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "olmocr-dev-comparison-20260729.json").write_text(
        """
        {
          "interpretation": {
            "scope": "development comparison",
            "oracle_warning": "diagnostic upper bound, not a conversion score",
            "claim_boundary": "does not prove universal fidelity"
          },
          "profiles": [{
            "name": "tool-a",
            "elapsed_seconds": 10,
            "mean_seconds_per_page": 1
          }],
          "three_tool_oracle": {
            "passed": 8,
            "failed": 2,
            "total": 10,
            "score": 0.8
          }
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()
    comparison = payload["fact_comparison"]
    assert comparison["three_tool_oracle"]["passed"] == 8
    assert "not a conversion score" in comparison["interpretation"]["oracle_warning"]


def test_benchmark_research_exposes_facsimile_without_mixing_semantic_score(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "olmocr-dev-richtext-facsimile-audit-v1-20260730.json").write_text(
        """
        {
          "status": "COMPLETED",
          "policy": {
            "source_pdf_hash_verified": true,
            "pixel_hash_recorded": true,
            "independent_same_renderer_rerender": true,
            "facsimile_affects_semantic_score": false,
            "frozen_holdout_used": false
          },
          "totals": {
            "documents": 14,
            "facsimile_pages": 14,
            "pixel_hash_matches": 14,
            "independent_rerender_hash_matches": 14
          },
          "failures": [],
          "interpretation": {
            "proves": "same-renderer repeatability",
            "does_not_prove": "semantic transcription accuracy"
          }
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()
    audit = payload["richtext_visual_audit"]
    assert audit["totals"]["pixel_hash_matches"] == 14
    assert audit["policy"]["facsimile_affects_semantic_score"] is False
    assert "semantic transcription" in audit["interpretation"]["does_not_prove"]


def test_benchmark_research_exposes_source_gold_audit_without_rewriting_score(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (
        reports / "olmocr-dev-source-gold-disagreement-audit-20260730.json"
    ).write_text(
        """
        {
          "status": "DEVELOPMENT_DIAGNOSTIC",
          "official_result": {
            "passed": 176,
            "total": 191,
            "score": 0.9214659685863874,
            "failed": 15,
            "rewritten_by_this_audit": false
          },
          "summary": {
            "reviewed_failures": 15,
            "gold_error": 8,
            "objective_mismatch": 2,
            "mixed_gold_and_model_error": 1,
            "model_error": 4
          },
          "items": [{
            "id": "example",
            "classification": "gold-error",
            "decision": "candidate matches source"
          }],
          "claim_boundary": "Official score remains unchanged."
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()
    audit = payload["source_gold_audit"]
    reference_audit = payload["source_reference_audit"]
    assert audit["official_result"]["passed"] == 176
    assert audit["official_result"]["rewritten_by_this_audit"] is False
    assert audit["summary"]["gold_error"] == 8
    assert reference_audit["summary"]["reference_annotation_error"] == 8
    assert reference_audit["items"][0]["reference_expectation"] == ""
    assert "unchanged" in audit["claim_boundary"]


def test_benchmark_research_exposes_synthetic_challenge_separately(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "pdf-evaluation-coverage-v2-20260804.json").write_text(
        """
        {
          "status": "COMPLETED_WITH_GAPS",
          "scope": "Coverage planning only.",
          "corpora": {
            "total_public_pages": 141,
            "development_pages": 84,
            "frozen_holdout_pages": 57,
            "complete_long_documents": 0
          },
          "formal_conversion_evaluation": {
            "currently_scored_comparable_pages": 14,
            "currently_scored_fact_tests": 191,
            "omnidocbench_dev_pages_prepared": 70,
            "omnidocbench_official_evaluation_status": "NOT_COMPLETED"
          },
          "axes": [{
            "axis": "mixed_script",
            "target_pages": 30,
            "observed_pages": 13,
            "gap_pages": 17,
            "comparability": "direct",
            "target_met": false,
            "evidence": "public"
          }],
          "summary": {
            "direct_axes": 1,
            "direct_axes_meeting_target": 0,
            "direct_axes_below_target": 1,
            "proxy_or_unmeasured_axes": 0,
            "unmeasured_axes": 0,
            "sample_set_sufficient_to_falsify_universal_100_percent": true,
            "sample_set_sufficient_to_prove_universal_100_percent": false
          },
          "priority_gaps": [],
          "synthetic_challenge_coverage": {
            "suite_id": "pdf-richtext-adversarial-v1.1",
            "generator_version": "1.1",
            "status": "GENERATED_UNEVALUATED",
            "provenance": {
              "public_benchmark": false,
              "holdout": false
            },
            "summary": {
              "documents": 6,
              "pages": 417,
              "semantic_gold_documents": 2,
              "semantic_gold_pages": 17,
              "performance_documents": 4,
              "performance_pages": 400
            },
            "axis_coverage": {
              "math": {"pages": 213, "documents": 3}
            },
            "source_validation": {
              "status": "VALIDATED_SOURCE_STRUCTURE",
              "passed": true
            },
            "visual_qa": {
              "status": "VISUAL_QA_PASSED",
              "passed": true
            },
            "internal_experiment_eligible": true,
            "public_counts_unchanged": true,
            "public_ranking_eligible": false,
            "claim_boundary": "Synthetic evidence stays separate."
          }
        }
        """,
        encoding="utf-8",
    )
    (
        reports
        / "pdf-richtext-adversarial-v1.1-source-validation-20260731.json"
    ).write_text(
        """
        {
          "status": "VALIDATED_SOURCE_STRUCTURE",
          "passed": true,
          "manifest_sha256": "abc123"
        }
        """,
        encoding="utf-8",
    )
    (
        reports / "pdf-richtext-adversarial-v1.1-visual-qa-20260731.json"
    ).write_text(
        """
        {
          "status": "VISUAL_QA_PASSED",
          "passed": true,
          "inspected_pages": ["mixed.pdf#page=1"],
          "checks": {"rtl_visual_order": true},
          "formula_layout_observed": ["stacked fraction"]
        }
        """,
        encoding="utf-8",
    )
    (reports / "pdf-richtext-adversarial-v1-visual-qa-20260731.json").write_text(
        """
        {
          "suite_id": "pdf-richtext-adversarial-v1",
          "status": "VISUAL_QA_FAILED",
          "defects": [{}, {}, {}, {}, {}],
          "ranking_eligible": false
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()
    challenge = payload["synthetic_challenge_suite"]
    assert challenge["summary"]["pages"] == 417
    assert challenge["summary"]["semantic_gold_pages"] == 17
    assert challenge["source_validation"]["manifest_sha256"] == "abc123"
    assert challenge["visual_qa"]["checks"]["rtl_visual_order"] is True
    assert challenge["internal_experiment_eligible"] is True
    assert challenge["public_ranking_eligible"] is False
    assert challenge["public_counts_unchanged"] is True
    assert challenge["failed_predecessor"]["defect_count"] == 5
    assert challenge["failed_predecessor"]["ranking_eligible"] is False


def test_benchmark_research_exposes_synthetic_tool_comparison(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    comparison = (
        reports
        / "pdf-richtext-adversarial-v1.1-tool-comparison-v2-20260731.json"
    )
    comparison.write_text(
        """
        {
          "status": "COMPLETED",
          "benchmark": {
            "suite_id": "pdf-richtext-adversarial-v1.1",
            "documents": 2,
            "pages": 17,
            "fact_checks": 720,
            "same_source_and_gold_for_all_tools": true,
            "holdout": false,
            "public_benchmark": false
          },
          "claim_boundary": "Development-only exact fact comparison.",
          "time_budget": {
            "budget_seconds_per_100_pages": 1800,
            "conversion_completion_is_mandatory": true
          },
          "profiles": [{
            "framework": "opendataloader-pdf",
            "version": "2.5.0",
            "normalized": {
              "total": {
                "total": 720,
                "passed": 478,
                "failed": 242,
                "fact_check_rate": 0.6638888888888889
              },
              "by_type": {}
            },
            "semantic_runtime": {"budget_gate_passed": true}
          }],
          "capability_matrix": [{
            "fact_type": "formula_semantic",
            "tools": {
              "opendataloader-pdf": {
                "total": 13,
                "passed": 0,
                "failed": 13,
                "fact_check_rate": 0
              }
            }
          }],
          "current_best_complete_profile": {
            "framework": "opendataloader-pdf",
            "normalized_passed": 478,
            "normalized_total": 720,
            "perfect_conversion_achieved": false
          },
          "observed_gaps": [],
          "improvement_targets": ["semantic formula reconstruction"]
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    payload = services.benchmark_research()
    result = payload["synthetic_tool_comparison"]
    assert result["benchmark"]["pages"] == 17
    assert result["profiles"][0]["normalized"]["total"]["passed"] == 478
    assert result["current_best_complete_profile"][
        "perfect_conversion_achieved"
    ] is False
    assert result["capability_matrix"][0]["fact_type"] == "formula_semantic"
    assert result["report"].endswith(
        "pdf-richtext-adversarial-v1.1-tool-comparison-v2-20260731.json"
    )


def test_benchmark_research_exposes_pdf_richtext_solution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    fixtures = {
        "pdf-richtext-adversarial-v1.2-opendataloader-2.5.0-local-fast-normalizer-numeric-script-v8-fact-v11-20260801.json": {
            "status": "COMPLETED",
            "benchmark": {"semantic_gold_pages": 17},
            "representations": {
                "normalized": {
                    "summary": {
                        "total": {
                            "total": 720,
                            "passed": 720,
                            "failed": 0,
                            "fact_check_rate": 1.0,
                        }
                    }
                }
            },
            "normalization": {"raw_pass_normalized_fail_count": 0},
        },
        "pdf-richtext-adversarial-v1.2-opendataloader-2.5.0-local-fast-performance-400-20260731.json": {
            "status": "COMPLETED",
            "summary": {
                "pages_continuity_passed": 400,
                "pages_total": 400,
                "blocks": 2000,
                "copy_controls": 2000,
                "invalid_unicode_documents": 0,
            },
            "time_budget": {
                "wall_seconds_per_100_pages": 3.34,
                "budget_seconds_per_100_pages": 1800,
            },
        },
        "pdf-richtext-adversarial-v1.2-source-validation-20260731.json": {
            "passed": True
        },
        "pdf-richtext-adversarial-v1.2-visual-qa-20260731.json": {
            "passed": True
        },
        "pdf-richtext-adversarial-v1.2-underline-source-geometry-v2-20260731.json": {
            "passed": True
        },
        "olmocr-dev-opendataloader-2.5.0-local-fast-normalizer-numeric-script-v8-20260801.json": {
            "schema_version": "1.0",
            "summary": {
                "expected_pages": 14,
                "present_pages": 14,
                "missing_page_count": 0,
                "invalid_utf8_page_count": 0,
                "total_tests": 191,
                "passed": 58,
                "score": 58 / 191,
                "evaluation_error_count": 0,
            },
        },
        "olmocr-dev-opendataloader-2.5.0-local-fast-20260729.json": {
            "summary": {"passed": 58},
        },
        "pdf-richtext-time-budget-frontier-20260803.json": {
            "status": "COMPLETED",
            "benchmark": {"pages": 14},
            "budget": {
                "strict_less_than_seconds_per_100_pages": 1800,
            },
            "best_observed_accuracy": {
                "profile": "falconest-fusion-1.3",
                "passed": 177,
                "total": 191,
                "extrapolated_seconds_per_100_pages": 10137.7,
                "within_extrapolated_budget": False,
            },
            "best_observed_budget_compliant_single_profile": {
                "name": "paddleocr-vl-vllm",
                "passed": 134,
                "total": 191,
                "extrapolated_seconds_per_100_pages": 1190.0,
                "within_extrapolated_budget": True,
            },
            "actual_100_page_throughput": {
                "case": "linear-algebra-strang-100p",
                "source_pages": 100,
                "represented_pages": 100,
                "warm_service_seconds_per_100_pages": 140.11,
                "cold_start_observed_seconds": 71,
                "cold_start_plus_conversion_seconds": 211.11,
                "strict_budget_seconds": 1800,
                "budget_margin_including_cold_start_seconds": 1588.89,
                "within_budget_including_cold_start": True,
                "validation_summary": {"pass": 18, "warn": 3, "fail": 0},
                "metrics": {
                    "block_count": 1866,
                    "formula_count": 3734,
                    "formula_structural_failures": 6,
                    "katex_pass_rate": 0.99866,
                    "table_count": 1,
                    "table_structure_coverage": 1.0,
                    "image_count": 18,
                    "image_description_coverage": 0.0,
                    "natural_language_coverage": 0.99839,
                    "natural_language_review_rate": 0.3827,
                },
                "replacement_characters": "0",
                "nonpass_checks": [
                    {
                        "status": "WARN",
                        "name": "formula_structure",
                        "detail": "formulas=3734, failures=6",
                    }
                ],
            },
            "diagnostic_oracles": [
                {
                    "kind": "single-output-page-oracle",
                    "passed": 156,
                    "total": 191,
                    "seconds_per_100_pages": 1790,
                    "deployable": False,
                    "gold_used_for_route_optimization": True,
                }
            ],
        },
        "paddle-vllm-045-100p-formula-env-inline-repair-v3-20260803.json": {
            "schema_version": "1.0",
            "status": "EXPERIMENTAL_NOT_PROMOTED",
            "gold_used_for_repairs": False,
            "holdout_used": False,
            "promoted": False,
            "baseline": {
                "formulas": 3734,
                "formula_structural_failures": 6,
                "katex_failures": 5,
                "katex_pass_rate": 0.9986609534,
            },
            "candidate": {
                "formulas": 3735,
                "formula_structural_failures": 4,
                "katex_failures": 2,
                "katex_pass_rate": 0.9994645248,
                "selected_repairs": 3,
                "rejected_repairs": 1,
            },
            "public_dev": {
                "passed": 134,
                "total": 191,
                "summary_regressions": 0,
                "repair_triggers": 0,
            },
            "claim_boundary": "Renderability is not semantic correctness.",
        },
        "paddle-100p-formula-residual-glm-ocr-candidates-20260804.json": {
            "status": "COMPLETED",
            "model": {
                "id": "zai-org/GLM-OCR",
                "revision": "ca5d8b3e287e52589e37c28385d9655ee4372f9d",
            },
            "policy": {"candidate_replacement_performed": False},
            "runtime": {
                "model_load_seconds": 20.4,
                "peak_vram_bytes": 2214834176,
            },
            "expected_items": 5,
            "completed_items": 5,
            "failed_items": 0,
            "elapsed_seconds": 19.82,
        },
        "paddle-100p-formula-residual-glm-ocr-qualitative-audit-20260804.json": {
            "status": "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC",
            "score_eligible": False,
            "summary": {
                "obvious_boundary_improvement_items": 2,
                "unsafe_or_materially_incorrect_items": 3,
                "complex_2d_formula_items": 2,
                "complex_2d_formula_safe_items": 0,
                "recommended_automatic_replacements": 0,
            },
            "routing_decision": "KEEP_PRIMARY_AND_ROUTE_RESIDUALS_TO_TIGHTER_SEGMENTATION_OR_SPECIALIST_MFR",
            "claim_boundary": "Non-scoring diagnostic only.",
        },
        "florence-2-picture-semantics-fixed5-20260803.json": {
            "status": "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
            "score_eligible": False,
            "promoted": False,
            "input_count": 5,
            "model": {
                "repository": "microsoft/Florence-2-large-ft",
                "revision": "7c0fd5647b7d9dc0670820f053197167946cc26f",
                "upstream_status": "UNMERGED_HUGGINGFACE_PR_42_KV_CACHE_FIX",
            },
            "runtime": {
                "task_count": 15,
                "model_load_seconds": 1.25,
                "experiment_seconds": 7.37,
                "model_gpu_allocated_mib": 1469.48,
            },
            "output_health": {
                "nonempty_raw_outputs": 15,
                "unicode_replacement_characters": 0,
                "dense_region_nonempty_items": 1,
            },
            "claim_boundary": "Exploratory runtime/output evidence only.",
        },
        "florence-2-picture-semantics-fixed5-qualitative-audit-20260803.json": {
            "status": "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC",
            "score_eligible": False,
            "summary": {"items_with_obvious_material_error": 5},
        },
        "glm-ocr-picture-regions-text-fixed5-20260803.json": {
            "status": "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
            "score_eligible": False,
            "promoted": False,
            "input_count": 5,
            "model": {
                "repository": "zai-org/GLM-OCR",
                "revision": "ca5d8b3e287e52589e37c28385d9655ee4372f9d",
            },
            "runtime": {
                "model_load_seconds": 1.35,
                "experiment_seconds": 3.94,
                "model_gpu_allocated_mib": 2112.23,
            },
            "output_health": {
                "nonempty_outputs": 5,
                "unicode_replacement_characters": 0,
            },
            "claim_boundary": "Fixed-input OCR output collection only.",
        },
        "glm-ocr-picture-regions-text-fixed5-qualitative-audit-20260803.json": {
            "status": "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC",
            "score_eligible": False,
            "summary": {"items_with_obvious_transcription_defect": 4},
        },
        "paddleocr-vl-picture-regions-fixed5-20260803.json": {
            "status": "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
            "score_eligible": False,
            "promoted": False,
            "input_count": 5,
            "model": {
                "repository": "PaddlePaddle/PaddleOCR-VL-1.6",
                "revision": "66317acc4c9fc17bd154591ce650735cd2855f3e",
                "server": "vLLM 0.12.0 candidate",
            },
            "runtime": {"experiment_seconds": 5.4, "task_count": 6},
            "output_health": {
                "nonempty_outputs": 6,
                "unicode_replacement_characters": 0,
            },
            "claim_boundary": "Fixed-input output collection only.",
        },
        "paddleocr-vl-picture-regions-fixed5-qualitative-audit-20260803.json": {
            "status": "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC",
            "score_eligible": False,
            "summary": {"items_with_obvious_transcription_defect": 5},
        },
        "infinity-parser2-flash-picture-regions-fixed5-20260804.json": {
            "status": "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
            "score_eligible": False,
            "promoted": False,
            "input_count": 5,
            "model": {
                "repository": "infly/Infinity-Parser2-Flash",
                "revision": "cfddc4106b0abc4706f05575a164f7dd35d09c46",
            },
            "runtime": {
                "model_load_seconds": 14.67,
                "experiment_seconds": 533.31,
                "peak_gpu_allocated_mib": 4870.09,
            },
            "output_health": {
                "json_parse_complete": 5,
                "items_with_nonempty_element_text": 0,
            },
            "cost_projection": {"linear_seconds_per_100_regions": 10666.14},
            "claim_boundary": "Document-layout output only.",
        },
        "infinity-parser2-flash-picture-regions-fixed5-qualitative-audit-20260804.json": {
            "status": "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC",
            "score_eligible": False,
            "routing_decision": "REJECT_FOR_PICTURE_REGION_TEXT_OR_SEMANTICS_PROFILE",
            "summary": {"items_with_obvious_scope_failure": 5},
        },
        "picture-region-four-provider-candidate-bundle-fixed5-20260804.json": {
            "status": "CANDIDATES_COLLECTED_AWAITING_GOLD_SELECTION",
            "score_eligible": False,
            "promoted": False,
            "automatic_selection_performed": False,
            "gold_or_review_content_loaded": False,
            "item_count": 5,
            "candidate_provider_count": 4,
            "items": [
                {"id": f"image-{index}", "selection": None}
                for index in range(5)
            ],
            "claim_boundary": "Aligned candidates only.",
        },
        "picture-region-candidate-bundle-fixed20-v2-20260805.json": {
            "status": "CANDIDATES_COLLECTED_AWAITING_GOLD_SELECTION",
            "score_eligible": False,
            "promoted": False,
            "automatic_selection_performed": False,
            "gold_or_review_content_loaded": False,
            "reference_manifest_loaded": False,
            "item_count": 20,
            "candidate_provider_count": 3,
            "items": [
                {"id": f"image-{index}", "selection": None}
                for index in range(20)
            ],
            "sources": [
                {
                    "provider": "florence-2",
                    "runtime": {"experiment_seconds": 32.44},
                    "output_health": {
                        "task_outputs": 60,
                        "nonempty_raw_outputs": 60,
                        "unicode_replacement_characters": 2,
                    },
                },
                {
                    "provider": "glm-ocr",
                    "runtime": {"experiment_seconds": 36.53},
                    "output_health": {
                        "outputs": 20,
                        "nonempty_outputs": 19,
                        "unicode_replacement_characters": 0,
                    },
                },
                {
                    "provider": "paddleocr-vl",
                    "runtime": {"experiment_seconds": 6.53},
                    "output_health": {
                        "task_outputs": 21,
                        "nonempty_outputs": 20,
                        "unicode_replacement_characters": 0,
                    },
                },
            ],
            "claim_boundary": "Aligned label-blind candidates only.",
        },
        "structure40-mineru-docling-same-page-matrix-v1-20260805.json": {
            "status": "COMPLETED_DEVELOPMENT_SAME_PAGE_MATRIX",
            "holdout": False,
            "full_richtext_score_eligible": False,
            "same_pages_for_all_methods_per_axis": True,
            "selection_prediction_blind": True,
            "axes": {
                "table": {
                    "same_page_count": 20,
                    "mineru": {"mean_quality": 0.7956},
                    "docling": {"mean_quality": 0.6261},
                    "wins": {"mineru": 16, "docling": 3, "ties": 1},
                },
                "reading_order": {
                    "same_page_count": 20,
                    "mineru": {"mean_quality": 0.7780},
                    "docling": {"mean_quality": 0.5477},
                    "wins": {"mineru": 11, "docling": 1, "ties": 8},
                },
            },
            "method_runs": [
                {
                    "method": "mineru-3.4.4-hybrid-high",
                    "seconds_per_100_pages_linear": 4282.97,
                    "within_strict_100_page_budget": False,
                },
                {
                    "method": "docling-2.114.0-standard-accurate",
                    "seconds_per_100_pages_linear": 820.22,
                    "within_strict_100_page_budget": True,
                },
            ],
            "claim_boundary": "Development same-page metrics only.",
        },
        "budgeted-structure-prerouter-oof-v1-20260805.json": {
            "status": "DEVELOPMENT_OOF_PREROUTER_DIAGNOSTIC_NOT_PROMOTED",
            "holdout": False,
            "promoted": False,
            "gold_used_at_inference": False,
            "gold_used_for_development_weight_fitting": True,
            "model": {"oof_pearson_predicted_vs_actual_gain": 0.1502},
            "budget": {
                "specialist_page_slots": 8,
                "selected_specialist_pages": 8,
                "projected_seconds_per_100_pages": 1771.99,
                "within_budget_projection": True,
                "actual_selected_page_runtime_measured": False,
            },
            "quality": {
                "table": {"route_minus_docling": 0.0195},
                "reading_order": {"route_minus_docling": 0.1225},
                "aggregate_40_axis_items": {
                    "docling_baseline_mean": 0.5869,
                    "budgeted_route_mean": 0.6580,
                    "route_minus_docling": 0.0710,
                },
            },
            "policy": {
                "selected_pages_with_positive_actual_gain_posthoc": 5,
                "selected_pages_with_nonpositive_actual_gain_posthoc": 3,
            },
            "budget_matched_random_reference": {
                "mean_route_minus_docling": 0.0445,
                "fraction_draws_at_or_below_oof_policy": 0.9183,
            },
            "budget_matched_oracle_upper_bound": {
                "quality": {
                    "aggregate_40_axis_items": {"budgeted_route_mean": 0.7257}
                }
            },
            "claim_boundary": "Development OOF diagnostic only.",
        },
    }
    for name, value in fixtures.items():
        (reports / name).write_text(
            json.dumps(value, ensure_ascii=False),
            encoding="utf-8",
        )
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    result = services.benchmark_research()["pdf_richtext_solution"]

    assert (
        result["status"]
        == "ACTUAL_100_PAGE_BUDGET_PASSED_WITH_QUALITY_WARNINGS"
    )
    assert result["semantic"]["passed"] == 720
    assert result["performance"]["pages_passed"] == 400
    assert result["performance"]["copy_controls"] == 2000
    assert result["public_dev"]["passed"] == 58
    assert result["public_dev"]["regressions"] == 0
    assert result["accuracy_frontier"]["accuracy_leader"]["passed"] == 177
    assert result["accuracy_frontier"]["budget_leader"]["passed"] == 134
    assert result["actual_100_page"]["represented_pages"] == 100
    assert result["actual_100_page"]["warm_seconds"] == pytest.approx(140.11)
    assert result["actual_100_page"]["warn"] == 3
    assert result["actual_100_page"]["formula_failures"] == 6
    assert result["formula_repair_candidate"]["promoted"] is False
    assert result["formula_repair_candidate"]["holdout_used"] is False
    assert result["formula_repair_candidate"]["baseline_formula_failures"] == 6
    assert result["formula_repair_candidate"]["candidate_formula_failures"] == 4
    assert result["formula_repair_candidate"]["baseline_katex_failures"] == 5
    assert result["formula_repair_candidate"]["candidate_katex_failures"] == 2
    assert result["formula_repair_candidate"]["selected_repairs"] == 3
    assert result["formula_repair_candidate"]["public_dev_regressions"] == 0
    assert result["formula_residual_routing"]["completed"] == 5
    assert result["formula_residual_routing"]["obvious_boundary_improvements"] == 2
    assert result["formula_residual_routing"]["unsafe_items"] == 3
    assert result["formula_residual_routing"]["complex_2d_safe_items"] == 0
    assert result["formula_residual_routing"]["automatic_replacements"] == 0
    assert result["formula_residual_routing"]["score_eligible"] is False
    assert result["region_gold_review"]["items"] == 15
    assert result["region_gold_review"]["axis_counts"] == {
        "table": 5,
        "reading_order": 5,
        "image_semantics": 5,
    }
    assert result["region_gold_review"]["human_verified"] is False
    assert result["region_gold_review"]["score_eligible"] is False
    assert result["region_gold_review"]["holdout"] is False
    assert result["image_semantics_gold_review"]["items"] == 20
    assert result["image_semantics_gold_review"]["unique_pages"] == 19
    assert len(result["image_semantics_gold_review"]["attribute_coverage"]["data_source"]) == 9
    assert result["image_semantics_gold_review"]["score_eligible"] is False
    assert result["picture_semantics_experiment"]["items"] == 5
    assert result["picture_semantics_experiment"]["tasks"] == 15
    assert result["picture_semantics_experiment"]["nonempty_raw_outputs"] == 15
    assert result["picture_semantics_experiment"]["dense_region_nonempty_items"] == 1
    assert result["picture_semantics_experiment"]["obvious_material_errors"] == 5
    assert result["picture_semantics_experiment"]["score_eligible"] is False
    assert result["picture_semantics_experiment"]["promoted"] is False
    assert result["glm_picture_text_experiment"]["items"] == 5
    assert result["glm_picture_text_experiment"]["nonempty_outputs"] == 5
    assert result["glm_picture_text_experiment"]["obvious_transcription_defects"] == 4
    assert result["glm_picture_text_experiment"]["score_eligible"] is False
    assert result["glm_picture_text_experiment"]["promoted"] is False
    assert result["paddle_picture_regions_experiment"]["items"] == 5
    assert result["paddle_picture_regions_experiment"]["tasks"] == 6
    assert result["paddle_picture_regions_experiment"]["nonempty_outputs"] == 6
    assert (
        result["paddle_picture_regions_experiment"][
            "obvious_transcription_defects"
        ]
        == 5
    )
    assert result["paddle_picture_regions_experiment"]["score_eligible"] is False
    assert result["paddle_picture_regions_experiment"]["promoted"] is False
    assert result["picture_candidate_bundle"]["items"] == 5
    assert result["picture_candidate_bundle"]["providers"] == 4
    assert result["picture_candidate_bundle"]["selected_items"] == 0
    assert result["picture_candidate_bundle"]["automatic_selection_performed"] is False
    assert result["picture_candidate_bundle"]["gold_or_review_content_loaded"] is False
    assert result["picture_candidate_bundle"]["score_eligible"] is False
    assert result["picture_candidate_bundle_v2"]["items"] == 20
    assert result["picture_candidate_bundle_v2"]["providers"] == 3
    assert result["picture_candidate_bundle_v2"]["selected_items"] == 0
    assert result["picture_candidate_bundle_v2"]["reference_manifest_loaded"] is False
    assert result["picture_candidate_bundle_v2"]["score_eligible"] is False
    assert result["picture_candidate_bundle_v2"]["provider_health"] == [
        {
            "provider": "florence-2",
            "tasks": 60,
            "nonempty": 60,
            "unicode_replacement_characters": 2,
            "experiment_seconds": 32.44,
        },
        {
            "provider": "glm-ocr",
            "tasks": 20,
            "nonempty": 19,
            "unicode_replacement_characters": 0,
            "experiment_seconds": 36.53,
        },
        {
            "provider": "paddleocr-vl",
            "tasks": 21,
            "nonempty": 20,
            "unicode_replacement_characters": 0,
            "experiment_seconds": 6.53,
        },
    ]
    assert result["structure_method_matrix"]["table"]["pages"] == 20
    assert result["structure_method_matrix"]["table"]["mineru_quality"] == pytest.approx(0.7956)
    assert result["structure_method_matrix"]["reading_order"]["docling_quality"] == pytest.approx(0.5477)
    assert result["structure_method_matrix"]["same_pages_for_all_methods_per_axis"] is True
    assert result["structure_method_matrix"]["selection_prediction_blind"] is True
    assert result["structure_method_matrix"]["mineru_within_budget"] is False
    assert result["structure_method_matrix"]["docling_within_budget"] is True
    assert result["budgeted_structure_prerouter"]["specialist_page_slots"] == 8
    assert result["budgeted_structure_prerouter"]["projected_seconds_per_100_pages"] == pytest.approx(1771.99)
    assert result["budgeted_structure_prerouter"]["within_budget_projection"] is True
    assert result["budgeted_structure_prerouter"]["actual_selected_page_runtime_measured"] is False
    assert result["budgeted_structure_prerouter"]["oof_pearson"] == pytest.approx(0.1502)
    assert result["budgeted_structure_prerouter"]["route_minus_docling"] == pytest.approx(0.0710)
    assert result["budgeted_structure_prerouter"]["random_percentile"] == pytest.approx(0.9183)
    assert result["budgeted_structure_prerouter"]["promoted"] is False
    assert result["infinity_picture_regions_experiment"]["items"] == 5
    assert result["infinity_picture_regions_experiment"]["json_parse_complete"] == 5
    assert (
        result["infinity_picture_regions_experiment"][
            "items_with_nonempty_element_text"
        ]
        == 0
    )
    assert result["infinity_picture_regions_experiment"]["obvious_scope_failures"] == 5
    assert (
        result["infinity_picture_regions_experiment"]["routing_decision"]
        == "REJECT_FOR_PICTURE_REGION_TEXT_OR_SEMANTICS_PROFILE"
    )
    assert result["infinity_picture_regions_experiment"]["score_eligible"] is False
    assert result["infinity_picture_regions_experiment"]["promoted"] is False
    assert result["quality_gates"]["actual_100_page_budget"] is True
    assert result["quality_gates"]["actual_100_page_formula_perfect"] is False
    assert result["quality_gates"]["holdout_used"] is False
    assert result["experience_url"] == "/api/v1/docs/pdf-richtext-design"


def test_benchmark_research_exposes_omnidoc_conversion_without_fake_score(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = tmp_path / "runs"
    reports = tmp_path / "reports"
    primary_root = runs / "omnidocbench-dev-20260730" / "mineru-hybrid-high"
    first_recovery_root = (
        runs
        / "omnidocbench-dev-20260730"
        / "mineru-hybrid-high-short-path-recovery"
    )
    short_recovery_root = (
        runs
        / "omnidocbench-dev-20260730"
        / "mineru-hybrid-high-short-root-recovery-v2"
    )
    official_eval_root = primary_root / "official-eval"
    for path in (
        primary_root,
        first_recovery_root,
        short_recovery_root,
        official_eval_root,
        reports,
    ):
        path.mkdir(parents=True, exist_ok=True)
    (primary_root / "experiment.json").write_text(
        """
        {
          "status":"PARTIAL_FAILURE","framework":"mineru",
          "version":"3.4.4","mode":"hybrid-high","split":"dev",
          "expected_documents":70,"completed_documents":66,
          "failed_documents":4,"elapsed_seconds":2862
        }
        """,
        encoding="utf-8",
    )
    (primary_root / "merged-experiment-short-root.json").write_text(
        """
        {
          "status":"COMPLETED","expected_documents":70,
          "completed_documents":70,"failed_documents":0,
          "primary_elapsed_seconds":2862,
          "recovery_elapsed_seconds":136,"elapsed_seconds":2998
        }
        """,
        encoding="utf-8",
    )
    (first_recovery_root / "experiment.json").write_text(
        """
        {"status":"PARTIAL_FAILURE","expected_documents":4,
         "completed_documents":0,"failed_documents":4}
        """,
        encoding="utf-8",
    )
    records = ",".join(
        """
        {"source_sha256":"same","staged_source_sha256":"same",
         "content_changed_for_retry":false}
        """
        for _ in range(4)
    )
    (short_recovery_root / "experiment.json").write_text(
        (
            '{"status":"COMPLETED","expected_documents":4,'
            '"completed_documents":4,"failed_documents":0,'
            f'"records":[{records}]}}'
        ),
        encoding="utf-8",
    )
    (reports / "omnidocbench-dev-mineru-3.4.4-hybrid-high-20260730.json").write_text(
        """
        {
          "status":"FAILED",
          "prediction_inventory":{
            "expected_count":70,"present_count":70,"missing":[],
            "unexpected":[],"invalid_utf8":[],
            "invalid_unicode_sentinels":[]
          },
          "evaluator":{"image":"image@sha256:fixed","config_sha256":"cfg"},
          "official_summary":null,"official_metrics":null
        }
        """,
        encoding="utf-8",
    )
    (
        reports / "omnidocbench-official-evaluator-lock-20260730.json"
    ).write_text(
        """
        {
          "status":"VERIFIED",
          "verified_runtime":{
            "official_unit_tests_passed":48,
            "official_unit_tests_failed":0,
            "cdm_smoke_passed":true,"teds_smoke_passed":true
          },
          "policy":{"missing_predictions_score_as_empty_pages":true}
        }
        """,
        encoding="utf-8",
    )
    (official_eval_root / "docker.stderr.log").write_text(
        "permission denied while trying to connect to the docker API",
        encoding="utf-8",
    )
    (
        reports
        / "omnidocbench-dev-mineru-gold-free-quality-probes-v2-20260803.json"
    ).write_text(
        """
        {
          "status":"DEVELOPMENT_PROBE_STUDY_V2_NOT_PROMOTED",
          "page_count":70,
          "probe_contract":{"gold_used_at_runtime":false,"deterministic":true},
          "development_evaluation":{
            "severe_pages":18,"risk_score_auc":0.613,
            "learned_candidate":{
              "out_of_fold_auc":0.596,
              "promotion_status":"NOT_PROMOTED_HOLDOUT_REQUIRED",
              "thresholds":{"0.7":{"precision":0.615,"recall":0.444}}
            }
          },
          "routing_preview":{"route_counts":{"mineru_accept":31},"flagged_pages":39},
          "claim_boundary":"Development only; frozen holdout required."
        }
        """,
        encoding="utf-8",
    )
    (
        reports
        / "omnidocbench-dev-mineru-docling-cross-parser-complementarity-20260803.json"
    ).write_text(
        """
        {
          "status":"DEVELOPMENT_CROSS_PARSER_ROUTER_NOT_PROMOTED",
          "page_count":70,
          "methods":{
            "mineru":{"scorecard":{"overall_notebook":86.75}},
            "docling":{"scorecard":{"overall_notebook":67.05},
              "seconds_per_100_pages":820.2,"empty_predictions":1}
          },
          "axis_complementarity":{"table":{"docling_wins":5,"mineru_wins":25}},
          "page_mean_comparison":{"docling_meaningfully_better_pages":5},
          "gold_free_router_candidate":{
            "out_of_fold_auc":0.403,
            "promotion_status":"NOT_PROMOTED_FROZEN_HOLDOUT_REQUIRED"
          },
          "claim_boundary":"Development Gold; router not deployable."
        }
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(services, "BENCHMARK_RUNS", runs)
    monkeypatch.setattr(services, "BENCHMARK_REPORTS", reports)
    monkeypatch.setattr(
        services,
        "BENCHMARK_CANDIDATES",
        tmp_path / "missing-candidates.json",
    )
    monkeypatch.setattr(services, "OMNIDOC_SUBSET", tmp_path / "missing-omni.json")
    monkeypatch.setattr(
        services,
        "OLMOCR_SUBSET",
        tmp_path / "missing-olmocr.json",
    )

    baseline = services.benchmark_research()["omnidocbench_dev_baseline"]

    assert baseline["conversion"]["primary_completed_pages"] == 66
    assert baseline["conversion"]["merged_completed_pages"] == 70
    assert baseline["recovery"]["first_attempt_completed_pages"] == 0
    assert baseline["recovery"]["short_root_completed_pages"] == 4
    assert baseline["recovery"]["byte_identical_retries"] == 4
    assert baseline["predictions"]["present_pages"] == 70
    assert baseline["official_evaluation"]["score_available"] is False
    assert baseline["quality_probe"]["page_count"] == 70
    assert baseline["quality_probe"]["probe_contract"]["gold_used_at_runtime"] is False
    assert (
        baseline["quality_probe"]["development_evaluation"]["learned_candidate"]
        ["promotion_status"]
        == "NOT_PROMOTED_HOLDOUT_REQUIRED"
    )
    assert baseline["cross_parser_complementarity"]["page_count"] == 70
    assert (
        baseline["cross_parser_complementarity"]["page_mean_comparison"]
        ["docling_meaningfully_better_pages"]
        == 5
    )
    assert (
        baseline["cross_parser_complementarity"]["gold_free_router_candidate"]
        ["promotion_status"]
        == "NOT_PROMOTED_FROZEN_HOLDOUT_REQUIRED"
    )
    assert (
        baseline["official_evaluation"]["status"]
        == "BLOCKED_DOCKER_PERMISSION"
    )
    assert "not an accuracy score" in baseline["claim_boundary"]

    (
        reports
        / "omnidocbench-dev-mineru-3.4.4-hybrid-high-official-20260803.json"
    ).write_text(
        """
        {
          "status":"COMPLETED",
          "prediction_inventory":{
            "expected_count":70,"present_count":70,"missing":[],
            "unexpected":[],"invalid_utf8":[],
            "invalid_unicode_sentinels":[]
          },
          "evaluator":{
            "image":"image@sha256:fixed","config_sha256":"cfg",
            "elapsed_seconds":122.4
          },
          "official_summary":{
            "notebook_metric_summary":{
              "overall_notebook":86.75,
              "metrics":{
                "text_block_Edit_dist":{"raw":0.1407},
                "display_formula_CDM":{"notebook_value":97.06},
                "table_TEDS":{"notebook_value":77.26},
                "table_TEDS_structure_only":{"notebook_value":81.42},
                "reading_order_Edit_dist":{"raw":0.2045}
              }
            },
            "page_denominators":{"reading_order":{"Edit_dist":{"ALL":70}}}
          },
          "official_metrics":{"text_block":{"all":{"Edit_dist":0.1407}}}
        }
        """,
        encoding="utf-8",
    )

    scored = services.benchmark_research()["omnidocbench_dev_baseline"]
    evaluation = scored["official_evaluation"]
    assert evaluation["status"] == "COMPLETED"
    assert evaluation["score_available"] is True
    assert evaluation["scorecard"]["overall_notebook"] == 86.75
    assert evaluation["scorecard"]["display_formula_cdm_percent"] == 97.06
    assert evaluation["scorecard"]["table_teds_percent"] == 77.26
    assert evaluation["scorecard"]["text_block_edit_distance"] == 0.1407
    assert evaluation["scorecard"]["reading_order_edit_distance"] == 0.2045
    assert evaluation["legacy_docker_permission_failure_retained"] is True
    assert "development split" in scored["claim_boundary"]
    assert scored["frozen_holdout_used"] is False


def test_local_upload_is_idempotent_and_cancellable(client: TestClient) -> None:
    headers = {"X-Idempotency-Key": "same-request"}
    form = {
        "framework": "mineru",
        "version": "3.4.4",
        "mode": "hybrid-high",
        "source": "local",
    }
    first = client.post(
        "/api/v1/jobs",
        headers=headers,
        data=form,
        files={"file": ("sample.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
    )
    assert first.status_code == 200
    first_payload = first.json()
    assert first_payload["created"] is True

    second = client.post(
        "/api/v1/jobs",
        headers=headers,
        data=form,
        files={"file": ("sample.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
    )
    assert second.status_code == 200
    assert second.json()["created"] is False
    assert second.json()["job"]["id"] == first_payload["job"]["id"]

    cancelled = client.post(
        f"/api/v1/jobs/{first_payload['job']['id']}/cancel"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"


def test_rejects_cross_origin_mutation(client: TestClient) -> None:
    response = client.post(
        "/api/v1/jobs",
        headers={"Origin": "https://evil.example"},
        data={
            "framework": "mineru",
            "mode": "hybrid-high",
            "source": "local",
        },
        files={"file": ("sample.pdf", b"%PDF", "application/pdf")},
    )
    assert response.status_code == 403


def test_artifact_path_is_confined(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = tmp_path / "runs"
    run_dir = runs / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "document.json").write_text("{}", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(admin, "RUNS_ROOT", runs)

    good = client.get("/api/v1/artifacts/run-1/document.json")
    assert good.status_code == 200
    assert good.text == "{}"

    with pytest.raises(Exception):
        admin.artifact("run-1", "../secret.txt")


def test_artifact_inventory_groups_source_intermediate_and_final(
    client: TestClient, tmp_path: Path
) -> None:
    response = client.post(
        "/api/v1/jobs",
        headers={"X-Idempotency-Key": "artifact-index"},
        data={
            "framework": "mineru",
            "version": "3.4.4",
            "mode": "hybrid-high",
            "source": "local",
        },
        files={"file": ("sample.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
    )
    assert response.status_code == 200
    job = response.json()["job"]
    job_id = job["id"]

    run_dir = tmp_path / "runs" / job_id
    (run_dir / "raw").mkdir(parents=True)
    (run_dir / "validation").mkdir()
    (run_dir / "raw" / "middle.json").write_text("{}", encoding="utf-8")
    (run_dir / "document.md").write_text("# Result", encoding="utf-8")
    (run_dir / "document.html").write_text("<h1>Result</h1>", encoding="utf-8")
    (run_dir / "validation" / "report.json").write_text(
        '{"summary":{"pass":1,"warn":0,"fail":0}}',
        encoding="utf-8",
    )
    admin.STORE.update(job_id, run_dir=run_dir)

    inventory = client.get(f"/api/v1/jobs/{job_id}/artifacts")
    assert inventory.status_code == 200
    payload = inventory.json()
    categories = {item["category"] for item in payload["items"]}
    kinds = {item["kind"] for item in payload["items"]}
    assert {"source", "intermediate", "final", "validation"} <= categories
    assert {"pdf", "markdown", "html", "json"} <= kinds

    source = client.get(f"/api/v1/jobs/{job_id}/source")
    assert source.status_code == 200
    assert source.content.startswith(b"%PDF")
    assert source.headers["content-disposition"].startswith("inline")
    source_head = client.head(f"/api/v1/jobs/{job_id}/source")
    assert source_head.status_code == 200
    assert source_head.headers["accept-ranges"] == "bytes"

    markdown = client.get(
        f"/api/v1/artifacts/{job_id}/document.md"
    )
    assert markdown.status_code == 200
    assert markdown.text == "# Result"
    assert markdown.headers["content-disposition"].startswith("inline")


def test_benchmark_research_exposes_degradation_matrix_without_inflated_semantic_score() -> None:
    matrix = services.benchmark_research()["pdf_richtext_solution"]["degradation_matrix"]
    assert matrix["status"] == "FROZEN_SHARED_GPU_QUALITY_EVALUATED_CLEAN_TIMING_PENDING"
    assert matrix["independent_source_pages"] == 7
    assert matrix["derived_pages"] == 42
    assert matrix["derived_pages_are_not_independent_samples"] is True
    assert matrix["primary_metric"] == "semantic_core_fact_check_rate"
    assert matrix["gpu_ocr_status"] == "QUALITY_MEASURED_SHARED_LOAD_CLEAN_TIMING_PENDING"
    assert len(matrix["methods"]) == 3
    by_framework = {item["framework"]: item for item in matrix["methods"]}
    assert by_framework["native-pdf-object"]["primary_semantic_score"] == 0.0
    assert by_framework["opendataloader-pdf"]["primary_semantic_score"] == 0.0
    assert by_framework["opendataloader-pdf"]["diagnostic_all_checks_score"] == 0.092
    assert by_framework["docling"]["primary_semantic_score"] == pytest.approx(192 / 1344)
    assert by_framework["docling"]["timing_authoritative"] is False
    assert all(item["within_1800_seconds_per_100_pages"] for item in matrix["methods"])
    assert matrix["selected8_runtime_gate"]["status"] == "BLOCKED_SHARED_GPU_LOAD"
    assert matrix["selected8_runtime_gate"]["selected_count"] == 8
    assert matrix["selected8_runtime_gate"]["conversion_started"] is False
    assert matrix["selected8_runtime_gate"]["report"].endswith(
        "budgeted-structure-selected8-runtime-gate-20260806-rerun.json"
    )


def test_benchmark_research_exposes_real_crossdomain_blind_queue_separately() -> None:
    queue = services.benchmark_research()["pdf_richtext_solution"][
        "real_crossdomain_human_gold"
    ]
    assert queue["status"] == "AWAITING_TWO_DISTINCT_HUMAN_REVIEWERS"
    assert queue["items"] == 24
    assert queue["human_verified"] == 0
    assert queue["score_eligible"] == 0
    assert queue["corpora"] == {"omnidocbench": 17, "olmocr": 7}
    assert queue["valid_files"] == 0
    assert queue["distinct_reviewers"] == 0
    assert queue["holdout"] is False
    assert queue["derived_pages"] == 0
    assert len(queue["manifest_sha256"]) == 64
    assert queue["queue_audit_status"] == "PASS_QUEUE_READY_AWAITING_REVIEWERS"
    assert queue["queue_assets_verified"] == 24
    assert queue["queue_blank_review_contracts"] == 24
    assert queue["queue_audit_checks_passed"] == queue["queue_audit_checks_total"] == 12


def test_benchmark_research_exposes_nearby_image_caption_probe_as_unscored() -> None:
    probe = services.benchmark_research()["pdf_richtext_solution"][
        "nearby_image_caption_probe"
    ]
    assert probe["status"] == "NON_SCORING_CANDIDATE_PROBE"
    assert probe["image_blocks"] == 92
    assert probe["eligible_caption_blocks"] == 10
    assert probe["matched_items"] == 10
    assert probe["ambiguous_caption_blocks"] == 0
    assert probe["automatic_selection_performed"] is False
    assert probe["primary_semantics_changed"] is False
    assert probe["score_eligible"] is False
    assert probe["report"].endswith(
        "paddle-vllm-cpu-layout-holdout50-nearby-image-caption-probe-v2-20260806.json"
    )


def test_benchmark_research_exposes_image_crop_fallback_probe_as_unscored() -> None:
    probe = services.benchmark_research()["pdf_richtext_solution"][
        "image_crop_fallback_probe"
    ]
    assert probe["status"] == "NON_SCORING_CROP_FALLBACK_PROBE"
    assert probe["image_blocks"] == 92
    assert probe["crops_generated"] == 92
    assert probe["crop_coverage"] == 1.0
    assert probe["source_sha256_matches_run"] is True
    assert probe["primary_semantics_changed"] is False
    assert probe["score_eligible"] is False


def test_benchmark_research_exposes_consensus_safe_fusion_as_unscored() -> None:
    fusion = services.benchmark_research()["pdf_richtext_solution"][
        "consensus_safe_fusion"
    ]
    assert fusion["status"] == "COMPLETED"
    assert fusion["selection_mode"] == "consensus-safe"
    assert fusion["documents"] == 14
    assert fusion["safe_consensus_selections"] == 10
    assert fusion["selection_rejected"] == 93
    assert fusion["conflicts"] == 189
    assert fusion["candidate_only"] == 460
    assert fusion["documents_requiring_review"] == 14
    assert fusion["gold_used"] is False
    assert fusion["score_eligible"] is False


def test_benchmark_research_exposes_docx_export_claim_boundary() -> None:
    docx = services.benchmark_research()["pdf_richtext_solution"]["docx_export"]
    assert docx["status"] == "STRUCTURE_VERIFIED_WINDOWS_VISUAL_RENDER_VERIFIED_CROSS_PLATFORM_PENDING"
    assert docx["structure_verified"] is True
    assert docx["visual_render_available"] is True
    assert docx["visual_render_scope"] == "Windows WPS fixture"
    assert docx["visual_render_status"] == "WINDOWS_WPS_PASS_CROSS_PLATFORM_PENDING"
    assert docx["local_export_audit_status"] == "PASS_LOCAL_EXPORT_CONTRACTS"
    assert docx["local_export_audit_blocks"] == 1536
    assert docx["local_export_audit_html_blocks"] == 1536
    assert docx["local_export_audit_docx_blocks"] == 1536
    assert docx["local_export_audit_copy_controls"] == 1536
    assert docx["remote_protocol_role"] is False
    assert docx["score_eligible"] is False
    assert "tables_and_spans" in docx["supports"]


def test_benchmark_research_exposes_selected8_development_resource_profile() -> None:
    profile = services.benchmark_research()["pdf_richtext_solution"][
        "resilient_local_pdf"
    ]["development_selected8_composite"]
    assert profile["status"] == "COMPLETED"
    assert profile["pages"] == 8
    assert profile["represented_pages"] == 8
    assert profile["run_status"] == "NEEDS_REVIEW"
    assert profile["semantic_critical"] == 0
    assert profile["replacement_characters"] == 0
    assert profile["score_eligible"] is False
    assert profile["holdout"] is False
    assert profile["validation"] == {"pass": 19, "warn": 3, "fail": 0}
    assert "not a process-exclusive memory attribution" in profile["claim_boundary"]


def test_benchmark_research_exposes_selected8_vllm_fixed_formula_regression() -> None:
    profile = services.benchmark_research()["pdf_richtext_solution"][
        "resilient_local_pdf"
    ]["development_selected8_vllm_fixed"]
    assert profile["status"] == "COMPLETED"
    assert profile["pages"] == 8
    assert profile["run_status"] == "NEEDS_REVIEW"
    assert profile["formula_specialist_completed"] is True
    assert profile["formula_blocks_added"] == 5
    assert profile["formula_pages"] == 1
    assert profile["formula_alignment"]["reference_count"] == 9
    assert profile["formula_alignment"]["expanded_matched"] == 8
    assert profile["formula_alignment"]["expanded_coverage"] == 8 / 9
    assert profile["formula_structural_failures"] == 0
    assert profile["replacement_characters"] == 0
    assert profile["score_eligible"] is False
    assert profile["holdout"] is False


def test_benchmark_research_exposes_post_holdout_vllm_resource_diagnostic() -> None:
    profile = services.benchmark_research()["pdf_richtext_solution"][
        "resilient_local_pdf"
    ]["post_holdout_vllm_fixed_diagnostic"]
    assert profile["status"] == "ABORTED_NO_PAGE_OUTPUT_RESOURCE_CONTENTION"
    assert profile["pages"] == 50
    assert profile["elapsed_seconds"] == 938
    assert profile["page_level_semantic_outputs"] == 0
    assert profile["facsimile_pages_created"] == 50
    assert profile["gpu_memory_used_mib"] == 14873
    assert profile["gpu_utilization_percent"] == 100
    assert profile["official_holdout_unchanged"] is True
    assert profile["score_eligible"] is False


def test_benchmark_research_exposes_cpu_layout_vllm_diagnostic() -> None:
    profile = services.benchmark_research()["pdf_richtext_solution"][
        "resilient_local_pdf"
    ]["paddle_cpu_layout_selected8"]
    assert profile["status"] == "COMPLETED"
    assert profile["pages"] == 8
    assert profile["represented_pages"] == 8
    assert profile["blocks"] == 218
    assert profile["formula_blocks"] == 5
    assert profile["tables"] == 3
    assert profile["images"] == 25
    assert profile["image_description_coverage"] == 0
    assert profile["natural_language_coverage"] == 0.963302752293578
    assert profile["natural_language_review_rate"] == 0.12380952380952381
    assert profile["vram_peak_delta_mib"] == 128
    assert profile["replacement_characters"] == 0
    assert profile["validation"] == {"pass": 20, "warn": 2, "fail": 0}
    assert profile["score_eligible"] is False
    assert profile["holdout"] is False


def test_benchmark_research_exposes_cpu_layout_vllm_50_page_throughput() -> None:
    profile = services.benchmark_research()["pdf_richtext_solution"][
        "resilient_local_pdf"
    ]["paddle_cpu_layout_holdout50"]
    assert profile["status"] == "COMPLETED"
    assert profile["pages"] == 50
    assert profile["represented_pages"] == 50
    assert profile["wall_seconds"] == 160.99783149998984
    assert profile["linear_100p_seconds"] == 321.9956629999797
    assert profile["blocks"] == 1536
    assert profile["formulas"] == 106
    assert profile["tables"] == 151
    assert profile["images"] == 92
    assert profile["formula_structural_failures"] == 3
    assert profile["katex_failures"] == 6
    assert profile["image_description_coverage"] == 0
    assert profile["replacement_characters"] == 0
    assert profile["official_holdout_unchanged"] is True
    assert profile["score_eligible"] is False
    assert profile["holdout"] is False


def test_benchmark_research_exposes_completion_audit_without_fake_ready() -> None:
    audit = services.benchmark_research()["pdf_richtext_solution"]["completion_audit"]
    assert audit["overall"] == "NOT_READY"
    assert audit["release_ready"] is False
    by_id = {item["id"]: item for item in audit["requirements"]}
    assert by_id["runtime_budget"]["status"] == "PASS"
    assert by_id["text_semantics"]["status"] == "UNMEASURED"
    assert by_id["visual_fidelity"]["status"] == "UNMEASURED"
    assert len(audit["blocking_conditions"]) >= 4
    assert audit["report"].endswith("pdf-richtext-completion-audit-20260806.json")
