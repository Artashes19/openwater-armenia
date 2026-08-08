"""Assembly of the final agent response.

These exercise the guarantees the app makes about a model's output without
calling a model: source ids get checked, limitations are never empty, and
simulated data always gets labelled.
"""
from __future__ import annotations

from openwater.agent import DeepSeekAgent
from openwater.context import MapContext, resolve_region
from openwater.datastore import DataStore


def build(store: DataStore, payload: dict | None, **kwargs):
    agent = DeepSeekAgent(store)
    region = resolve_region(MapContext(), store)
    return agent._build_response(  # noqa: SLF001 - deliberately testing assembly
        payload,
        kwargs.get("fallback_text", ""),
        kwargs.get("operations", ["Queried 3 features"]),
        kwargs.get("used_source_ids", set()),
        region,
        kwargs.get("tool_call_count", 1),
    )


def test_evidence_keeps_valid_source_ids(store: DataStore):
    response = build(store, {
        "answer": "Two stations lie in the region.",
        "evidence": [{"statement": "Two stations found.", "feature_ids": ["station:a"],
                      "source_ids": ["src-test-derived"]}],
        "limitations": ["Positions are derived."],
    })
    assert response.evidence[0].source_ids == ["src-test-derived"]
    assert not response.warnings


def test_invented_source_id_is_stripped_and_flagged(store: DataStore):
    response = build(store, {
        "answer": "…",
        "evidence": [{"statement": "Claim.", "source_ids": ["src-test-derived", "src-fabricated"]}],
        "limitations": ["…"],
    })
    assert response.evidence[0].source_ids == ["src-test-derived"]
    assert any("src-fabricated" in w for w in response.warnings)


def test_evidence_with_no_source_at_all_is_flagged(store: DataStore):
    response = build(store, {
        "answer": "…",
        "evidence": [{"statement": "Unsourced claim.", "source_ids": []}],
        "limitations": ["…"],
    })
    assert any("source id" in w.lower() for w in response.warnings)


def test_limitations_are_never_empty(store: DataStore):
    response = build(store, {"answer": "…", "evidence": [], "limitations": []})
    assert response.limitations
    assert "did not state" in response.limitations[0]


def test_simulated_source_forces_a_limitation(store: DataStore):
    response = build(
        store,
        {"answer": "Discharge fell.", "evidence": [], "limitations": ["Thin sample."]},
        used_source_ids={"src-test-sim"},
    )
    assert any("simulated" in item.lower() for item in response.limitations)
    assert any(s["status"] == "simulated" for s in response.sources)


def test_missing_submit_answer_falls_back_to_text(store: DataStore):
    response = build(store, None, fallback_text="Here is a plain answer.")
    assert response.answer == "Here is a plain answer."
    assert any("submit_answer" in w for w in response.warnings)
    assert response.map_actions == []


def test_operations_are_reported_as_a_short_trace(store: DataStore):
    response = build(store, {"answer": "…", "limitations": ["…"]},
                     operations=["Queried 12 stations", "Compared two 30-day periods"])
    assert response.operations == ["Queried 12 stations", "Compared two 30-day periods"]


def test_map_actions_are_validated_through_the_same_path(store: DataStore):
    response = build(store, {
        "answer": "…",
        "limitations": ["…"],
        "map_actions": [
            {"action": "highlight_features", "feature_ids": ["station:a", "station:ghost"]},
            {"action": "rm_rf", "feature_ids": []},
        ],
    })
    assert [a["action"] for a in response.map_actions] == ["highlight_features"]
    assert response.map_actions[0]["feature_ids"] == ["station:a"]
    assert len(response.warnings) >= 2


def test_sources_are_resolved_to_full_records(store: DataStore):
    response = build(store, {"answer": "…", "limitations": ["…"]},
                     used_source_ids={"src-test-real", "src-test-derived"})
    ids = {s["id"] for s in response.sources}
    assert ids == {"src-test-real", "src-test-derived"}
    assert all("url" in s and "retrieved_at" in s for s in response.sources)
