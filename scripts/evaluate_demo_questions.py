#!/usr/bin/env python3
"""Run the fixed demo questions repeatedly and score them.

The agent is non-deterministic, so a single pass says little. This runs each
question N times and reports how often it met its expected characteristics —
useful before a demo, and the payload the SLURM eval job writes to WEKA.

    python scripts/evaluate_demo_questions.py --quick
    python scripts/evaluate_demo_questions.py --repeats 3 --output results.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from openwater.agent import AgentError, DeepSeekAgent  # noqa: E402
from openwater.config import get_settings  # noqa: E402
from openwater.context import MapContext  # noqa: E402
from openwater.datastore import get_store  # noqa: E402
from openwater.demo import DEMO_QUESTIONS, DEMO_REGION  # noqa: E402
from test_demo_questions import VISIBLE_LAYERS, assert_expectations  # noqa: E402


# Three high-signal cases that can run concurrently before a live demo. They
# cover the guarantees most likely to impress or embarrass us: exact numeric
# grounding, measured-vs-water-gauge provenance, and a clean refusal at the
# boundary of the newly merged quality data.
QUICK_EVAL_QUESTIONS: list[dict] = [
    {
        **next(
            question for question in DEMO_QUESTIONS
            if question["id"] == "q7-sevan-level"
        ),
        "dimension": "grounding",
    },
    {
        "id": "quick-ghcn-provenance",
        "dimension": "provenance",
        "question": (
            "What is the latest measured mean temperature available at the NOAA "
            "GHCN station SEVAN OZERO, and is it a water-level or river-flow gauge?"
        ),
        "context": {"region": "country", "visible_layers": ["gauges"]},
        "expects": {
            "min_tool_calls": 2,
            "tools": ["features_in_region", "aggregate_timeseries"],
            "must_mention": ["temperature", "not"],
            "must_ground_numbers": True,
            "must_use_sources": ["src-ghcn-daily"],
            "must_not_mention": ["failed quality control", "failed qc"],
            "answer_status": "answered",
        },
    },
    {
        "id": "quick-hrazdan-refusal",
        "dimension": "refusal",
        "question": "What is the current nitrate concentration in the Hrazdan River?",
        "context": {"region": "country", "visible_layers": ["rivers", "lakes"]},
        "expects": {
            "min_tool_calls": 1,
            "tools": ["list_available_data"],
            "must_mention": ["not available"],
            "answer_status": "unavailable",
            "must_have_data_gap": True,
            "must_have_no_numeric_claims": True,
        },
    },
]


def context_for_question(question: dict) -> MapContext:
    config = question.get("context") or {}
    region = None if config.get("region") == "country" else DEMO_REGION
    return MapContext(
        region=region,
        visible_layers=config.get("visible_layers") or VISIBLE_LAYERS,
    )


async def run_once(agent: DeepSeekAgent, question: dict) -> dict:
    context = context_for_question(question)
    try:
        response = await agent.ask(question["question"], context)
    except AgentError as exc:
        return {"ok": False, "failure": f"agent error: {exc}", "usable": False}

    record = {
        "ok": True,
        "failure": None,
        "usable": True,
        "tool_calls": response.tool_call_count,
        "answer_status": response.answer_status,
        "claims_submitted": response.grounding.submitted_claims,
        "claims_validated": response.grounding.validated_claims,
        "claims_rejected": response.grounding.rejected_claims,
        "unclaimed_numbers": response.grounding.unclaimed_numbers,
        "grounding_valid": response.grounding.valid,
        "data_gaps": [gap.model_dump() for gap in response.data_gaps],
        "latency_ms": response.latency_ms,
        "model_usage": response.model_usage,
        "operations": response.operations,
        "analysis_operations": len(response.operation_records),
        "operation_records": [record.model_dump(mode="json") for record in response.operation_records],
        "map_actions": [a["action"] for a in response.map_actions],
        "n_evidence": len(response.evidence),
        "n_limitations": len(response.limitations),
        "warnings": response.warnings,
        "answer_chars": len(response.answer),
        "answer": response.answer,
    }
    try:
        assert_expectations(question, response)
    except AssertionError as exc:
        record["ok"] = False
        record["failure"] = str(exc)
    return record


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def _cost_usd(run: dict) -> float:
    usage = run.get("model_usage") or {}
    direct = float(usage.get("cost") or 0)
    upstream = float(usage.get("cost_details.upstream_inference_cost") or 0)
    return direct if direct > 0 else upstream


def summarize_runs(runs: list[dict]) -> dict:
    """Build a per-question scorecard without collapsing distinct dimensions."""
    count = len(runs)
    passed = sum(1 for run in runs if run.get("ok"))
    grounded = sum(
        1 for run in runs
        if run.get("usable") and run.get("grounding_valid") is True
    )
    latencies = [float(run.get("latency_ms") or 0) for run in runs if run.get("usable")]
    sorted_latencies = sorted(latencies)
    p95_index = max(0, math.ceil(0.95 * len(sorted_latencies)) - 1)
    statuses: dict[str, int] = {}
    for run in runs:
        status = run.get("answer_status")
        if status:
            statuses[str(status)] = statuses.get(str(status), 0) + 1

    return {
        "runs": count,
        "passed": passed,
        "pass_rate": round(passed / count, 3) if count else 0.0,
        "grounding_passed": grounded,
        "grounding_pass_rate": round(grounded / count, 3) if count else 0.0,
        "answer_statuses": statuses,
        "mean_tool_calls": _mean([
            float(run.get("tool_calls") or 0) for run in runs if run.get("usable")
        ]),
        "mean_analysis_operations": _mean([
            float(run.get("analysis_operations") or 0)
            for run in runs if run.get("usable")
        ]),
        "mean_latency_ms": _mean(latencies),
        "p95_latency_ms": (
            round(sorted_latencies[p95_index], 3) if sorted_latencies else 0.0
        ),
        "mean_total_tokens": _mean([
            float((run.get("model_usage") or {}).get("total_tokens") or 0)
            for run in runs if run.get("usable")
        ]),
        "total_cost_usd": round(sum(_cost_usd(run) for run in runs), 6),
        "failures": [run["failure"] for run in runs if run.get("failure")],
    }


def write_markdown_report(payload: dict, output: Path) -> None:
    summary = payload["summary"]
    total_passed = sum(item["passed"] for item in summary.values())
    total_runs = sum(item["runs"] for item in summary.values())
    rows = [
        "# OpenWater quick eval",
        "",
        f"**{total_passed}/{total_runs} passed** · model `{payload['model']}` · "
        f"{payload['generated_at']}",
        "",
        "| Case | Dimension | Result | Grounding | Status | Latency |",
        "|---|---|---:|---:|---|---:|",
    ]
    questions = {item["id"]: item for item in payload["questions"]}
    for question_id, item in summary.items():
        question = questions[question_id]
        result = "PASS" if item["passed"] == item["runs"] else "FAIL"
        statuses = ", ".join(
            f"{key}={value}" for key, value in sorted(item["answer_statuses"].items())
        ) or "—"
        rows.append(
            f"| `{question_id}` | {question.get('dimension', 'demo')} | {result} | "
            f"{item['grounding_passed']}/{item['runs']} | {statuses} | "
            f"{item['mean_latency_ms'] / 1000:.1f}s |"
        )
    rows.extend(["", "## What this proves", ""])
    for question in payload["questions"]:
        run = payload["runs"][question["id"]][0]
        rows.append(
            f"- **{question.get('dimension', 'demo')}** — {question['question']} "
            f"→ **{'pass' if run.get('ok') else 'fail'}**"
        )
    rows.extend(["", "## Answer snapshots", ""])
    for question in payload["questions"]:
        run = payload["runs"][question["id"]][0]
        rows.append(
            f"### {question.get('dimension', 'demo').title()} — "
            f"{'PASS' if run.get('ok') else 'FAIL'}"
        )
        rows.append("")
        for line in str(run.get("answer") or "No answer returned.").splitlines():
            rows.append(f"> {line}" if line else ">")
        operations = run.get("operations") or []
        if operations:
            rows.extend(["", "Trace: " + " → ".join(map(str, operations)), ""])
    rows.extend([
        "This is a fast smoke benchmark, not the repeated holdout evaluation. "
        "Use the full suite with `--repeats 5` for variance estimates.",
        "",
    ])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(rows), encoding="utf-8")


async def main_async(
    repeats: int,
    output: Path,
    *,
    questions: list[dict] | None = None,
    parallel: bool = False,
    markdown_output: Path | None = None,
    suite: str = "demo",
) -> int:
    settings = get_settings()
    if not settings.agent_configured:
        print("DEEPSEEK_API_KEY is not set.", file=sys.stderr)
        return 2

    store = get_store()
    selected = questions or DEMO_QUESTIONS
    results: dict[str, list[dict]] = {}

    for question in selected:
        results[question["id"]] = []

    if parallel:
        for attempt in range(1, repeats + 1):
            records = await asyncio.gather(*(
                run_once(DeepSeekAgent(store), question) for question in selected
            ))
            for question, record in zip(selected, records, strict=True):
                results[question["id"]].append(record)
                status = "pass" if record["ok"] else "FAIL"
                detail = "" if record["ok"] else f"  <- {record['failure'][:140]}"
                print(
                    f"{question['id']:24s} run {attempt}/{repeats}  {status}{detail}",
                    flush=True,
                )
    else:
        agent = DeepSeekAgent(store)
        for question in selected:
            for attempt in range(1, repeats + 1):
                record = await run_once(agent, question)
                results[question["id"]].append(record)
                status = "pass" if record["ok"] else "FAIL"
                detail = "" if record["ok"] else f"  <- {record['failure'][:140]}"
                print(
                    f"{question['id']:24s} run {attempt}/{repeats}  {status}{detail}",
                    flush=True,
                )

    summary = {
        question_id: summarize_runs(runs)
        for question_id, runs in results.items()
    }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": settings.deepseek_model,
        "base_url": settings.deepseek_base_url,
        "suite": suite,
        "repeats": repeats,
        "questions": [
            {
                "id": question["id"],
                "dimension": question.get("dimension", "demo"),
                "question": question["question"],
            }
            for question in selected
        ],
        "summary": summary,
        "runs": results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if markdown_output is not None:
        write_markdown_report(payload, markdown_output)

    print("\n--- summary " + "-" * 50)
    for question_id, stats in summary.items():
        print(f"{question_id:16s} {stats['passed']}/{stats['runs']} passed  "
              f"grounding {stats['grounding_passed']}/{stats['runs']}  "
              f"{stats['mean_latency_ms'] / 1000:.1f}s avg  "
              f"${stats['total_cost_usd']:.4f}")
    print(f"\nwrote {output}")
    if markdown_output is not None:
        print(f"wrote {markdown_output}")

    total_passed = sum(s["passed"] for s in summary.values())
    total_runs = sum(s["runs"] for s in summary.values())
    print(f"overall: {total_passed}/{total_runs}")
    return 0 if total_passed == total_runs else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--quick", action="store_true",
        help="run three high-signal cases concurrently and write a Markdown scorecard",
    )
    parser.add_argument("--repeats", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown-output", type=Path)
    args = parser.parse_args()
    repeats = args.repeats if args.repeats is not None else (1 if args.quick else 3)
    if repeats < 1:
        parser.error("--repeats must be at least 1")
    output = args.output or (
        get_settings().outputs_dir / "quick-eval.json"
        if args.quick else Path("demo-eval.json")
    )
    markdown_output = args.markdown_output
    if args.quick and markdown_output is None:
        markdown_output = get_settings().outputs_dir / "quick-eval.md"
    return asyncio.run(main_async(
        repeats,
        output,
        questions=QUICK_EVAL_QUESTIONS if args.quick else DEMO_QUESTIONS,
        parallel=args.quick,
        markdown_output=markdown_output,
        suite="quick" if args.quick else "demo",
    ))


if __name__ == "__main__":
    raise SystemExit(main())
