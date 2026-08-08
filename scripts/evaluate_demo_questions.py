#!/usr/bin/env python3
"""Run the fixed demo questions repeatedly and score them.

The agent is non-deterministic, so a single pass says little. This runs each
question N times and reports how often it met its expected characteristics —
useful before a demo, and the payload the SLURM eval job writes to WEKA.

    python scripts/evaluate_demo_questions.py --repeats 3 --output results.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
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


async def run_once(agent: DeepSeekAgent, question: dict) -> dict:
    context = MapContext(region=DEMO_REGION, visible_layers=VISIBLE_LAYERS)
    try:
        response = await agent.ask(question["question"], context)
    except AgentError as exc:
        return {"ok": False, "failure": f"agent error: {exc}", "usable": False}

    record = {
        "ok": True,
        "failure": None,
        "usable": True,
        "tool_calls": response.tool_call_count,
        "operations": response.operations,
        "map_actions": [a["action"] for a in response.map_actions],
        "n_evidence": len(response.evidence),
        "n_limitations": len(response.limitations),
        "warnings": response.warnings,
        "answer_chars": len(response.answer),
    }
    try:
        assert_expectations(question, response)
    except AssertionError as exc:
        record["ok"] = False
        record["failure"] = str(exc)
    return record


async def main_async(repeats: int, output: Path) -> int:
    settings = get_settings()
    if not settings.agent_configured:
        print("DEEPSEEK_API_KEY is not set.", file=sys.stderr)
        return 2

    agent = DeepSeekAgent(get_store())
    results: dict[str, list[dict]] = {}

    for question in DEMO_QUESTIONS:
        runs = []
        for attempt in range(1, repeats + 1):
            record = await run_once(agent, question)
            runs.append(record)
            status = "pass" if record["ok"] else "FAIL"
            detail = "" if record["ok"] else f"  <- {record['failure'][:140]}"
            print(f"{question['id']:16s} run {attempt}/{repeats}  {status}{detail}", flush=True)
        results[question["id"]] = runs

    summary = {
        question_id: {
            "runs": len(runs),
            "passed": sum(1 for r in runs if r["ok"]),
            "pass_rate": round(sum(1 for r in runs if r["ok"]) / len(runs), 3),
            "mean_tool_calls": round(
                sum(r.get("tool_calls", 0) for r in runs) / len(runs), 2
            ),
            "failures": [r["failure"] for r in runs if r["failure"]],
        }
        for question_id, runs in results.items()
    }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": settings.deepseek_model,
        "base_url": settings.deepseek_base_url,
        "repeats": repeats,
        "summary": summary,
        "runs": results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n--- summary " + "-" * 50)
    for question_id, stats in summary.items():
        print(f"{question_id:16s} {stats['passed']}/{stats['runs']} passed  "
              f"({stats['mean_tool_calls']} tool calls avg)")
    print(f"\nwrote {output}")

    total_passed = sum(s["passed"] for s in summary.values())
    total_runs = sum(s["runs"] for s in summary.values())
    print(f"overall: {total_passed}/{total_runs}")
    return 0 if total_passed == total_runs else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("demo-eval.json"))
    args = parser.parse_args()
    return asyncio.run(main_async(args.repeats, args.output))


if __name__ == "__main__":
    raise SystemExit(main())
