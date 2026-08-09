"""Structured operation records and adversarial numeric-claim validation."""
from __future__ import annotations

import pytest

from openwater.datastore import DataStore
from openwater.grounding import (
    ClaimFact,
    build_operation_record,
    find_unclaimed_numbers,
    model_tool_result,
    validate_claims,
)
from openwater.tools import spatial, timeseries


def comparison_record(store: DataStore, *, aligned: bool = True):
    right_date = "2025-06-30" if aligned else "2024-06-30"
    result = timeseries.compare_metrics(
        store,
        "station:a",
        "level_m",
        "station:a",
        "target_level_m" if aligned else "level_m",
        left_date="2025-06-30",
        right_date=right_date,
    )
    return build_operation_record("op-3", "compare_metrics", {}, result, 1.25)


def submitted(fact: ClaimFact, statement: str) -> dict:
    payload = fact.model_dump(exclude={"record_ids", "tool"})
    for field in ("entity_id", "date", "period_start", "period_end"):
        payload[field] = payload.get(field) or ""
    payload["statement"] = statement
    return payload


def fact(record, statistic: str) -> ClaimFact:
    return next(item for item in record.facts if item.statistic == statistic)


def test_comparison_exposes_auditable_claim_facts(store: DataStore):
    record = comparison_record(store)
    gap = fact(record, "absolute_difference")

    assert gap.value == pytest.approx(1.07)
    assert gap.unit == "m"
    assert gap.date == "2025-06-30"
    assert gap.entity_id == "station:a"
    assert len(gap.record_ids) == 2
    assert gap.source_ids == ["src-test-sim"]


def test_model_payload_is_compact_but_operation_record_keeps_support(store: DataStore):
    record = comparison_record(store)
    payload = model_tool_result(record)

    assert payload["operation_id"] == "op-3"
    assert payload["claimable_facts"]
    assert all("record_ids" not in item for item in payload["claimable_facts"])
    assert fact(record, "difference").record_ids


def test_exact_claim_is_canonicalised_from_the_operation(store: DataStore):
    record = comparison_record(store)
    gap = fact(record, "absolute_difference")
    statement = "The shortfall was 1.07 m on 30 June 2025."

    claims, summary, warnings = validate_claims(
        [submitted(gap, statement)], [record], statement
    )

    assert not warnings
    assert summary.valid
    assert claims[0].record_ids == gap.record_ids
    assert claims[0].source_ids == gap.source_ids


@pytest.mark.parametrize(
    ("field", "wrong"),
    [
        ("operation_id", "op-99"),
        ("entity_id", "station:b"),
        ("metric", "discharge_m3s"),
        ("statistic", "mean"),
        ("value", 1.08),
        ("unit", "km"),
        ("date", "2025-08-07"),
        ("source_ids", ["src-fabricated"]),
    ],
)
def test_changed_claim_tuple_is_rejected(
    store: DataStore, field: str, wrong: object
):
    record = comparison_record(store)
    gap = fact(record, "absolute_difference")
    statement = "The shortfall was 1.07 m on 30 June 2025."
    raw = submitted(gap, statement)
    raw[field] = wrong

    claims, summary, warnings = validate_claims([raw], [record], statement)

    assert not claims
    assert summary.rejected_claims == 1
    assert any(field in warning for warning in warnings)


def test_unknown_fact_id_is_rejected(store: DataStore):
    record = comparison_record(store)
    raw = submitted(fact(record, "absolute_difference"), "The gap was 1.07 m.")
    raw["fact_id"] = "op-3:invented"

    claims, summary, warnings = validate_claims([raw], [record], "The gap was 1.07 m.")

    assert not claims
    assert summary.rejected_claims == 1
    assert any("unknown fact" in warning for warning in warnings)


def test_claim_statement_may_be_a_parallel_structured_description(store: DataStore):
    record = comparison_record(store)
    raw = submitted(fact(record, "absolute_difference"), "The gap was 1.07 m.")

    claims, summary, warnings = validate_claims(
        [raw], [record], "A different sentence says 1.07 m."
    )

    assert claims
    assert summary.rejected_claims == 0
    assert warnings == []


def test_claim_statement_cannot_smuggle_in_another_number(store: DataStore):
    record = comparison_record(store)
    raw = submitted(
        fact(record, "absolute_difference"),
        "The gap was 1.07 m, not the invented 42 m.",
    )

    claims, summary, warnings = validate_claims(
        [raw], [record], "The gap was 1.07 m, not the invented 42 m."
    )

    assert not claims
    assert summary.rejected_claims == 1
    assert any("42" in warning for warning in warnings)


def test_prose_guard_accepts_commas_rounding_and_claim_date(store: DataStore):
    record = comparison_record(store)
    left = fact(record, "left_value")
    statement = "The official level was 1,900.22 m on 30 June 2025."
    claim = submitted(left, statement)
    claims, summary, warnings = validate_claims([claim], [record], statement)

    assert claims
    assert summary.unclaimed_numbers == []
    assert warnings == []


def test_prose_guard_reports_unsupported_number(store: DataStore):
    record = comparison_record(store)
    gap = fact(record, "absolute_difference")
    statement = "The shortfall was 1.07 m."
    claim = gap.model_copy(update={"statement": statement})

    assert find_unclaimed_numbers(statement + " A made-up figure is 42 m.", [claim]) == ["42"]


def test_directional_prose_may_use_magnitude_of_negative_fact(store: DataStore):
    record = comparison_record(store)
    difference = fact(record, "difference")
    statement = "The level was 1.07 m below the target."

    claims, summary, warnings = validate_claims(
        [submitted(difference, statement)], [record], statement
    )

    assert claims[0].value == pytest.approx(-1.07)
    assert summary.unclaimed_numbers == []
    assert warnings == []


def test_unaligned_values_are_not_claimable_as_a_difference(store: DataStore):
    record = comparison_record(store, aligned=False)

    assert not [
        item for item in record.facts
        if item.statistic in {"difference", "absolute_difference", "percent_difference"}
    ]


def test_observation_record_ids_are_stable_and_present(store: DataStore):
    frame = store.observations
    reloaded = DataStore(store.seed_dir).observations

    assert frame["record_id"].notna().all()
    assert frame["record_id"].str.startswith("obs:").all()
    assert frame["record_id"].tolist() == reloaded["record_id"].tolist()


def test_exhaustive_category_counts_are_claimable_and_auditable(store: DataStore):
    region = store.feature("admin:test:region").geometry
    result = spatial.count_features_by_category(
        store, region, layers=["stations"], group_by="kind"
    )
    record = build_operation_record(
        "op-4", "count_features_by_category", {}, result, 0.5
    )

    total = next(item for item in record.facts if item.statistic == "total")
    group = next(item for item in record.facts if item.statistic == "group_count")

    assert total.value == 3
    assert len(total.record_ids) == 3
    assert group.entity_id == "stations:station"
    assert group.value == 3
    assert group.source_ids == ["src-test-derived"]
    assert all(
        "record_ids" not in fact
        for fact in model_tool_result(record)["claimable_facts"]
    )
