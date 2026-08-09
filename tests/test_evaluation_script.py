"""Deterministic checks for the repeated live-evaluation scorecard."""
from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_demo_questions.py"
SPEC = importlib.util.spec_from_file_location("evaluate_demo_questions", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
summarize_runs = MODULE.summarize_runs


def test_eval_summary_keeps_grounding_performance_and_cost_separate():
    runs = [
        {
            "ok": True,
            "usable": True,
            "grounding_valid": True,
            "answer_status": "answered",
            "tool_calls": 4,
            "analysis_operations": 3,
            "latency_ms": 10_000,
            "model_usage": {"total_tokens": 100, "cost": 0.02},
            "failure": None,
        },
        {
            "ok": False,
            "usable": True,
            "grounding_valid": False,
            "answer_status": "partial",
            "tool_calls": 6,
            "analysis_operations": 4,
            "latency_ms": 20_000,
            "model_usage": {
                "total_tokens": 200,
                "cost": 0,
                "cost_details.upstream_inference_cost": 0.03,
            },
            "failure": "unclaimed number",
        },
    ]

    summary = summarize_runs(runs)

    assert summary["pass_rate"] == 0.5
    assert summary["grounding_pass_rate"] == 0.5
    assert summary["answer_statuses"] == {"answered": 1, "partial": 1}
    assert summary["mean_analysis_operations"] == 3.5
    assert summary["mean_latency_ms"] == 15_000
    assert summary["p95_latency_ms"] == 20_000
    assert summary["mean_total_tokens"] == 150
    assert summary["total_cost_usd"] == 0.05


def test_eval_summary_handles_an_unusable_run_without_dividing_by_zero():
    summary = summarize_runs([
        {"ok": False, "usable": False, "failure": "agent error"}
    ])

    assert summary["pass_rate"] == 0
    assert summary["grounding_pass_rate"] == 0
    assert summary["mean_latency_ms"] == 0


def test_quick_suite_is_small_and_covers_the_three_demo_risks():
    cases = MODULE.QUICK_EVAL_QUESTIONS
    assert len(cases) == 3
    assert {case["dimension"] for case in cases} == {
        "grounding", "provenance", "refusal",
    }
    assert len({case["id"] for case in cases}) == len(cases)


def test_quick_country_case_does_not_inherit_the_demo_polygon():
    refusal = next(
        case for case in MODULE.QUICK_EVAL_QUESTIONS
        if case["dimension"] == "refusal"
    )
    context = MODULE.context_for_question(refusal)
    assert context.region is None
    assert context.visible_layers == ["rivers", "lakes"]


def test_markdown_report_is_a_compact_scorecard(tmp_path):
    output = tmp_path / "quick.md"
    payload = {
        "model": "test-model",
        "generated_at": "2026-08-09T00:00:00Z",
        "questions": [{
            "id": "one", "dimension": "grounding", "question": "Question?",
        }],
        "summary": [{
            "passed": 1,
        }],
    }
    payload["summary"] = {
        "one": {
            "passed": 1,
            "runs": 1,
            "grounding_passed": 1,
            "answer_statuses": {"answered": 1},
            "mean_latency_ms": 1250,
        }
    }
    payload["runs"] = {"one": [{"ok": True}]}

    MODULE.write_markdown_report(payload, output)

    text = output.read_text()
    assert "1/1 passed" in text
    assert "grounding" in text
    assert "1.2s" in text
