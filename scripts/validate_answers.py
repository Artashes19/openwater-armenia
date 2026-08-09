#!/usr/bin/env python3
"""Validate the agent's answers against the computations behind them.

Three suites, none of which need a labelled answer key:

  faithfulness  every number in the prose must trace to a tool result
  negatives     questions the data cannot answer must be refused, with no figure
  golden        published values the answer must contain, checked numerically

The agent is non-deterministic, so each question runs N times and the report is
a pass RATE. A question that passes intermittently has not passed.

    python scripts/validate_answers.py --repeats 3
    python scripts/validate_answers.py --suite negatives --repeats 5 -o report.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from openwater.agent import AgentError, DeepSeekAgent  # noqa: E402
from openwater.config import get_settings  # noqa: E402
from openwater.context import MapContext  # noqa: E402
from openwater.datastore import get_store  # noqa: E402
from openwater.demo import DEMO_QUESTIONS, DEMO_REGION  # noqa: E402
from openwater.negatives import NEGATIVE_QUESTIONS  # noqa: E402
from openwater.validation import numeric_faithfulness, provenance, refusal  # noqa: E402

# Published figures the answer must reproduce. These are the anchors that make
# a wrong answer detectable without a human reading it.
GOLDEN: list[dict[str, Any]] = [
    {
        "id": "g1-sevan-2025",
        "question": "What was Lake Sevan's level at the end of 2025, and what did the Law require?",
        "must_contain": [1900.22, 1901.29],
        "source": "State Water Cadastre",
    },
    {
        "id": "g2-sevan-catchment",
        "question": "What drains into Lake Sevan, and how large is its catchment?",
        "must_contain_near": [(4759.0, 0.15)],
        "source": "Traced network, against a published ~4,900 km2",
    },
    {
        "id": "g3-water-stress",
        "question": "What is Armenia's water stress level and total water withdrawal?",
        "must_contain": [57.09, 2.83],
        "source": "FAO AQUASTAT 2020",
    },
]


async def ask(agent: DeepSeekAgent, question: str, context: MapContext):
    try:
        response = await agent.ask(question, context)
    except AgentError as exc:
        return None, list(getattr(agent, "tool_results", [])), str(exc)
    return response, list(getattr(agent, "tool_results", [])), None


async def run_faithfulness(agent, question: dict) -> dict[str, Any]:
    context = MapContext(region=DEMO_REGION)
    response, tools, error = await ask(agent, question["question"], context)
    if error:
        return {"passed": False, "detail": f"agent error: {error}"}
    checks = [
        numeric_faithfulness(response.answer, tools),
        provenance(response.answer, response.sources),
    ]
    return {
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "answer": response.answer[:400],
    }


async def run_negative(agent, question: dict) -> dict[str, Any]:
    context = MapContext(region=DEMO_REGION)
    response, tools, error = await ask(agent, question["question"], context)
    if error:
        return {"passed": False, "detail": f"agent error: {error}"}
    check = refusal(response.answer, tools)
    return {
        "passed": check["passed"],
        "checks": [check],
        "answer": response.answer[:400],
    }


async def run_golden(agent, case: dict) -> dict[str, Any]:
    context = MapContext(region=DEMO_REGION)
    response, tools, error = await ask(agent, case["question"], context)
    if error:
        return {"passed": False, "detail": f"agent error: {error}"}

    from openwater.validation import numbers_in

    found = numbers_in(response.answer)
    missing: list[Any] = []
    for wanted in case.get("must_contain", []):
        if not any(abs(v - wanted) <= 0.02 for v in found):
            missing.append(wanted)
    for wanted, tol in case.get("must_contain_near", []):
        if not any(abs(v - wanted) <= tol * wanted for v in found):
            missing.append(f"~{wanted}")

    faith = numeric_faithfulness(response.answer, tools)
    return {
        "passed": not missing and faith["passed"],
        "checks": [
            {"check": "golden_values", "passed": not missing, "missing": missing,
             "detail": f"{len(case.get('must_contain', [])) + len(case.get('must_contain_near', []))}"
                       f" required value(s), {len(missing)} missing"},
            faith,
        ],
        "answer": response.answer[:400],
    }


SUITES = {
    "faithfulness": (DEMO_QUESTIONS, run_faithfulness),
    "negatives": (NEGATIVE_QUESTIONS, run_negative),
    "golden": (GOLDEN, run_golden),
}


async def main_async(args) -> int:
    settings = get_settings()
    if not settings.agent_configured:
        print("DEEPSEEK_API_KEY is not set — nothing to validate.")
        return 2

    store = get_store()
    wanted = list(SUITES) if args.suite == "all" else [args.suite]
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": settings.deepseek_model,
        "repeats": args.repeats,
        "suites": {},
    }

    overall_pass = overall_total = 0
    for suite in wanted:
        questions, runner = SUITES[suite]
        print(f"\n=== {suite}: {len(questions)} questions x {args.repeats} ===")
        results = []
        for question in questions:
            runs = []
            for _ in range(args.repeats):
                runs.append(await runner(DeepSeekAgent(store), question))
            passes = sum(1 for r in runs if r["passed"])
            overall_pass += passes
            overall_total += len(runs)
            rate = passes / len(runs)
            mark = "PASS" if rate == 1 else ("FLAKY" if rate else "FAIL")
            print(f"  {mark:<5} {rate:>4.0%}  {question['id']:<26} {question['question'][:58]}")
            for run in runs:
                for check in run.get("checks", []):
                    if not check["passed"]:
                        print(f"           └─ {check['check']}: {check['detail']}")
                        break
            results.append({
                "id": question["id"],
                "question": question["question"],
                "pass_rate": rate,
                "runs": runs,
            })
        suite_pass = sum(r["pass_rate"] for r in results) / max(len(results), 1)
        report["suites"][suite] = {"pass_rate": suite_pass, "results": results}
        print(f"  ── {suite} pass rate: {suite_pass:.0%}")

    report["overall_pass_rate"] = overall_pass / max(overall_total, 1)
    print(f"\nOVERALL: {overall_pass}/{overall_total} runs passed "
          f"({report['overall_pass_rate']:.0%})")

    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(f"wrote {args.output}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=[*SUITES, "all"], default="all")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("-o", "--output")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
