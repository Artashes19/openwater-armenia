"""The fixed demo set.

Structural checks always run. The end-to-end checks call the real model, so they
are opt-in:

    OPENWATER_LIVE_AGENT=1 pytest tests/test_demo_questions.py -v
"""
from __future__ import annotations

import os

import pytest
from shapely.geometry import shape

from openwater.agent import AgentResponse, DeepSeekAgent
from openwater.context import MapContext
from openwater.datastore import DataStore
from openwater.demo import DEMO_QUESTIONS, DEMO_REGION
from openwater.tools import spatial

LIVE = os.environ.get("OPENWATER_LIVE_AGENT") == "1"

# Which trace line proves a given tool actually ran.
TRACE_MARKERS = {
    "list_available_data": "data inventory",
    "features_in_region": "features in",
    "nearby_features": "proximity",
    "compare_periods": "compared two",
    "compare_metrics": "computed",
    "aggregate_timeseries": "aggregated",
    "compare_regions": "between two regions",
    "trace_network": "traced",
    "summarize_permits": "permit rows by",
    "trace_entity_relations": "typed relations",
    "analyze_residential_water_pressure": "residential developments",
    "analyze_water_losses_and_stress": "armstat transit losses",
    "simulate_new_permit_impact": "pre-screened proposed permit",
}

VISIBLE_LAYERS = ["rivers", "lakes", "reservoirs", "stations"]


# -- structural -------------------------------------------------------------
def test_demo_region_is_a_valid_polygon():
    geometry = shape(DEMO_REGION)
    assert geometry.is_valid
    assert geometry.area > 0


def test_demo_region_actually_contains_data(seed_store: DataStore):
    """A demo question over an empty box would prove nothing."""
    result = spatial.features_in_region(seed_store, DEMO_REGION, layers=VISIBLE_LAYERS)
    assert result["count_by_layer"].get("stations", 0) >= 5
    assert result["count_by_layer"].get("rivers", 0) >= 5
    assert result["count_by_layer"].get("reservoirs", 0) >= 1


def test_demo_region_has_comparable_observations(seed_store: DataStore):
    """Precipitation is the metric every observation point carries."""
    from openwater.tools import timeseries

    station_ids = [
        f["id"]
        for f in spatial.features_in_region(seed_store, DEMO_REGION, layers=["stations"])["features"]
    ]
    result = timeseries.compare_periods(seed_store, station_ids, "precipitation_mm", period_days=30)
    assert result["count"] > 0
    assert result["n_declines"] + result["n_increases"] > 0


def test_every_demo_question_is_well_formed():
    assert len(DEMO_QUESTIONS) >= 5
    ids = [q["id"] for q in DEMO_QUESTIONS]
    assert len(ids) == len(set(ids))
    for question in DEMO_QUESTIONS:
        assert question["question"].strip().endswith(("?", ".")) or "?" in question["question"]
        assert question["expects"]["min_tool_calls"] >= 1
        for tool in question["expects"].get("tools", []):
            assert tool in TRACE_MARKERS, f"unknown tool '{tool}' in {question['id']}"


def test_at_least_one_question_is_multi_step_and_updates_the_map():
    multi = [
        q for q in DEMO_QUESTIONS
        if q["expects"]["min_tool_calls"] >= 3 and q["expects"].get("must_produce_map_action")
    ]
    assert multi, "the demo set must contain a multi-step, map-updating investigation"


# -- end to end -------------------------------------------------------------
def assert_expectations(question: dict, response: AgentResponse) -> None:
    expects = question["expects"]
    trace = " ".join(response.operations).lower()
    answer = response.answer.lower()
    limitations = " ".join(response.limitations).lower()
    everything = f"{answer} {limitations}"

    assert response.tool_call_count >= expects["min_tool_calls"], (
        f"{question['id']}: only {response.tool_call_count} tool calls"
    )

    for tool in expects.get("tools", []):
        assert TRACE_MARKERS[tool] in trace, f"{question['id']}: {tool} did not run — trace: {trace}"

    # Numeric formatting is presentation, not correctness: ``1900.22`` and
    # ``1,900.22`` are the same value. The old raw substring check rejected a
    # correct live answer solely because it included a thousands separator.
    mentionable_answer = answer.replace(",", "")
    for phrase in expects.get("must_mention", []):
        assert phrase.lower().replace(",", "") in mentionable_answer, (
            f"{question['id']}: answer never mentions '{phrase}'"
        )

    if expects.get("must_produce_map_action"):
        assert response.map_actions, f"{question['id']}: produced no map action"

    if expects.get("must_label_modelled"):
        assert any(word in everything for word in ("modelled", "modeled", "reanalysis", "era5")), (
            f"{question['id']}: never said the values are modelled rather than measured"
        )
    # Nothing is simulated any more; claiming otherwise is a factual error.
    assert "simulated" not in answer, f"{question['id']}: called real data simulated"

    if expects.get("must_state_limitations"):
        # A model may express several caveats in one paragraph or split them
        # across list items. Require substantive limitation text, not a
        # particular presentation shape.
        assert response.limitations and len(limitations.strip()) >= 40, (
            f"{question['id']}: limitations too thin"
        )

    if expects.get("must_caveat_proximity"):
        assert any(
            word in everything for word in ("causation", "cause", "proximity", "straight-line",
                                            "does not", "not evidence")
        ), f"{question['id']}: no proximity caveat"

    if expects.get("must_ground_numbers"):
        assert response.claims, f"{question['id']}: submitted no validated numeric claims"
        assert response.grounding.rejected_claims == 0, (
            f"{question['id']}: {response.grounding.rejected_claims} claims were rejected"
        )
        assert not response.grounding.unclaimed_numbers, (
            f"{question['id']}: unclaimed numbers {response.grounding.unclaimed_numbers}"
        )

    expected_status = expects.get("answer_status")
    if expected_status:
        assert response.answer_status == expected_status, (
            f"{question['id']}: status {response.answer_status!r}, expected {expected_status!r}"
        )

    if expects.get("must_have_data_gap"):
        assert response.data_gaps, f"{question['id']}: returned no structured data gap"

    if expects.get("must_have_no_numeric_claims"):
        assert not response.claims, f"{question['id']}: refusal included numeric claims"
        assert not response.grounding.unclaimed_numbers, (
            f"{question['id']}: refusal included unclaimed numbers"
        )

    for phrase in expects.get("must_not_mention", []):
        assert phrase.lower() not in everything, (
            f"{question['id']}: unexpectedly mentioned {phrase!r}"
        )

    used_source_ids = {
        str(source.get("id")) for source in response.sources if isinstance(source, dict)
    }
    for source_id in expects.get("must_use_sources", []):
        assert source_id in used_source_ids, (
            f"{question['id']}: expected source {source_id!r}, got {sorted(used_source_ids)}"
        )

    # Applies to every answer: nothing may cite a source that does not exist.
    assert not [w for w in response.warnings if "unknown source" in w.lower()], response.warnings


def test_numeric_expectations_accept_thousands_separators():
    question = {
        "id": "formatted-number",
        "expects": {"min_tool_calls": 1, "must_mention": ["1900", "1901"]},
    }
    response = AgentResponse(
        answer="Lake Sevan was at 1,900.22 m against 1,901.29 m.",
        limitations=["This comparison does not establish a cause."],
        tool_call_count=1,
    )

    assert_expectations(question, response)


def test_substantive_limitations_can_be_one_paragraph():
    question = {
        "id": "one-paragraph-limitations",
        "expects": {"min_tool_calls": 1, "must_state_limitations": True},
    }
    response = AgentResponse(
        answer="The comparison is available.",
        limitations=[
            "Only two dated readings are available, and these data cannot establish a cause."
        ],
        tool_call_count=1,
    )

    assert_expectations(question, response)


@pytest.mark.skipif(not LIVE, reason="set OPENWATER_LIVE_AGENT=1 to call the model")
@pytest.mark.parametrize("question", DEMO_QUESTIONS, ids=lambda q: q["id"])
async def test_demo_question_end_to_end(question: dict, seed_store: DataStore):
    agent = DeepSeekAgent(seed_store)
    context = MapContext(region=DEMO_REGION, visible_layers=VISIBLE_LAYERS)
    response = await agent.ask(question["question"], context)
    try:
        assert_expectations(question, response)
    except AssertionError as exc:
        # Live failures are intermittent. Preserve the response context needed
        # to distinguish a brittle assertion from a real agent defect without
        # paying for another blind model run.
        pytest.fail(
            f"{exc}\n"
            f"answer: {response.answer}\n"
            f"limitations: {response.limitations}\n"
            f"operations: {response.operations}\n"
            f"warnings: {response.warnings}",
            pytrace=False,
        )
