"""Assembly of the final agent response.

These exercise the guarantees the app makes about a model's output without
calling a model: source ids get checked, limitations are never empty, and
simulated data always gets labelled.
"""
from __future__ import annotations

import json

import pytest

from openwater.agent import (
    DeepSeekAgent,
    SYSTEM_PROMPT,
    _merge_usage,
    _parse_arguments,
    _submission_grounding_errors,
)
from openwater.config import Settings
from openwater.context import MapContext, resolve_region
from openwater.datastore import DataStore
from openwater.grounding import ClaimFact, OperationRecord


def test_prompt_separates_source_status_from_measurement_and_qc():
    prompt = SYSTEM_PROMPT.lower()
    assert "source status is provenance, not method or quality control" in prompt
    assert "ghcn's `secondary` label does not mean" in prompt


def test_prompt_distinguishes_official_operands_from_computed_legal_gap():
    prompt = SYSTEM_PROMPT.lower()
    assert "difference is computed by this project's" in prompt
    assert "never say the gap itself is officially recorded" in prompt


def build(store: DataStore, payload: dict | None, **kwargs):
    agent = DeepSeekAgent(store)
    region = resolve_region(MapContext(), store)
    return agent._build_response(  # noqa: SLF001 - deliberately testing assembly
        answer_payload=payload,
        fallback_text=kwargs.get("fallback_text", ""),
        operations=kwargs.get("operations", ["Queried 3 features"]),
        operation_records=kwargs.get("operation_records", []),
        used_source_ids=kwargs.get("used_source_ids", set()),
        region=region,
        tool_call_count=kwargs.get("tool_call_count", 1),
        latency_ms=kwargs.get("latency_ms", 0.0),
        model_usage=kwargs.get("model_usage", {}),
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


def supported_claim() -> tuple[OperationRecord, dict]:
    fact = ClaimFact(
        fact_id="op-1:fact-1",
        operation_id="op-1",
        tool="trace_network",
        entity_id="lake:test",
        metric="catchment_area",
        statistic="start_catchment_km2",
        value=12.0,
        unit="km2",
        source_ids=["src-test-real"],
    )
    operation = OperationRecord(
        id="op-1", tool="trace_network", arguments={}, result={}, facts=[fact], elapsed_ms=2.5
    )
    claim = fact.model_dump(exclude={"record_ids", "tool"})
    for field in ("date", "period_start", "period_end"):
        claim[field] = ""
    claim["statement"] = "The catchment covers 12 km2."
    return operation, claim


def test_validated_claims_are_returned_with_machine_readable_trace(store: DataStore):
    operation, claim = supported_claim()
    response = build(
        store,
        {
            "answer_status": "answered",
            "answer": claim["statement"],
            "claims": [claim],
            "data_gaps": [],
            "limitations": ["The network excludes pipes."],
        },
        operation_records=[operation],
        latency_ms=123.4,
        model_usage={"total_tokens": 42},
    )

    assert response.answer_status == "answered"
    assert response.claims[0].fact_id == claim["fact_id"]
    assert response.grounding.validated_claims == 1
    assert response.grounding.unclaimed_numbers == []
    assert response.operation_records[0].elapsed_ms == 2.5
    assert response.latency_ms == 123.4
    assert response.model_usage["total_tokens"] == 42
    assert {source["id"] for source in response.sources} == {"src-test-real"}


def test_unavailable_answer_requires_and_preserves_data_gaps(store: DataStore):
    response = build(store, {
        "answer_status": "unavailable",
        "answer": "Nitrate data is not available.",
        "claims": [],
        "data_gaps": [{
            "requested_data": "nitrate concentration",
            "reason": "No water-quality observations are loaded.",
        }],
        "limitations": ["No water-quality dataset is present."],
    })

    assert response.answer_status == "unavailable"
    assert response.data_gaps[0].requested_data == "nitrate concentration"
    assert not any("no structured data gap" in warning for warning in response.warnings)


def test_unclaimed_answer_number_is_visible_to_the_evaluator(store: DataStore):
    response = build(store, {
        "answer": "The unsupported value is 42 m.",
        "claims": [],
        "limitations": ["This is deliberately invalid."],
    })

    assert response.grounding.unclaimed_numbers == ["42"]
    assert any("no validated claim" in warning for warning in response.warnings)


def test_submission_gate_rejects_unclaimed_numeric_text():
    operation, claim = supported_claim()
    payload = {
        "answer_status": "answered",
        "answer": claim["statement"] + " An invented value is 42 km2.",
        "claims": [claim],
        "data_gaps": [],
    }

    errors = _submission_grounding_errors(payload, [operation])

    assert any("42" in error for error in errors)


def test_submission_gate_accepts_fully_grounded_draft():
    operation, claim = supported_claim()
    payload = {
        "answer_status": "answered",
        "answer": claim["statement"],
        "claims": [claim],
        "data_gaps": [],
    }

    assert _submission_grounding_errors(payload, [operation]) == []


def test_submission_gate_requires_gap_for_unavailable_status():
    errors = _submission_grounding_errors(
        {
            "answer_status": "unavailable",
            "answer": "The requested data is unavailable.",
            "claims": [],
            "data_gaps": [],
        },
        [],
    )

    assert any("data_gaps" in error for error in errors)


@pytest.mark.asyncio
async def test_agent_rejects_and_repairs_an_ungrounded_submission(
    store: DataStore, monkeypatch: pytest.MonkeyPatch
):
    settings = Settings()
    settings.deepseek_api_key = "test-key"
    settings.agent_max_tool_rounds = 1
    settings.agent_answer_repair_rounds = 1
    replies = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "draft-1",
                "type": "function",
                "function": {
                    "name": "submit_answer",
                    "arguments": json.dumps({
                        "answer_status": "answered",
                        "answer": "The invented value is 42 m.",
                        "claims": [],
                        "data_gaps": [],
                        "evidence": [],
                        "limitations": ["This draft is invalid."],
                        "map_actions": [],
                    }),
                },
            }],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "draft-2",
                "type": "function",
                "function": {
                    "name": "submit_answer",
                    "arguments": json.dumps({
                        "answer_status": "unavailable",
                        "answer": "The requested value is unavailable.",
                        "claims": [],
                        "data_gaps": [{
                            "requested_data": "the requested value",
                            "reason": "No supporting observations are loaded.",
                        }],
                        "evidence": [],
                        "limitations": ["No supporting dataset is present."],
                        "map_actions": [],
                    }),
                },
            }],
        },
    ]
    seen_messages: list[list[dict]] = []

    async def fake_chat(self, client, messages, specs):  # noqa: ANN001, ARG001
        seen_messages.append(json.loads(json.dumps(messages)))
        return replies.pop(0), {"total_tokens": 10}

    monkeypatch.setattr(DeepSeekAgent, "_chat", fake_chat)

    response = await DeepSeekAgent(store, settings).ask(
        "What is the unsupported value?", MapContext()
    )

    assert response.answer_status == "unavailable"
    assert response.grounding.valid
    assert response.tool_call_count == 2
    assert response.model_usage["total_tokens"] == 20
    assert "Rejected an ungrounded draft" in response.operations[0]
    rejection = next(
        item for item in seen_messages[1]
        if item.get("role") == "tool" and item.get("tool_call_id") == "draft-1"
    )
    assert json.loads(rejection["content"])["accepted"] is False


def test_string_tool_arguments_are_parsed():
    assert _parse_arguments('{"metric": "level_m"}') == {"metric": "level_m"}
    assert _parse_arguments("not json") == {}


def test_numeric_model_usage_accumulates_across_rounds():
    total: dict[str, float | int] = {"prompt_tokens": 10}
    _merge_usage(total, {
        "prompt_tokens": 5,
        "cost": 0.25,
        "cost_details": {"upstream_inference_cost": 0.2},
        "ignored": "not numeric",
    })

    assert total == {
        "prompt_tokens": 15,
        "cost": 0.25,
        "cost_details.upstream_inference_cost": 0.2,
    }


def test_gemini_native_detection_and_translation(store: DataStore):
    from openwater.agent import (
        _gemini_parts_to_message,
        _is_gemini_native,
        _messages_to_gemini,
        _specs_to_gemini_declarations,
    )
    from openwater.tools.registry import tool_specs

    assert _is_gemini_native("https://aiplatform.googleapis.com/v1/publishers/google/models")
    assert _is_gemini_native("https://generativelanguage.googleapis.com/v1beta/models")
    assert not _is_gemini_native("https://generativelanguage.googleapis.com/v1beta/openai")
    assert not _is_gemini_native("https://openrouter.ai/api/v1")

    decls = _specs_to_gemini_declarations(tool_specs(store))
    assert any(d["name"] == "submit_answer" for d in decls)
    # Empty-parameter tools omit `parameters`; `default` keys are stripped.
    list_decl = next(d for d in decls if d["name"] == "list_available_data")
    assert "parameters" not in list_decl
    assert '"default"' not in json.dumps(decls)

    raw_parts = [
        {"thought": True, "text": "internal thought"},
        {"functionCall": {"name": "list_available_data", "args": {}}, "thoughtSignature": "sig123"},
    ]
    assistant_msg = _gemini_parts_to_message(raw_parts)
    assert assistant_msg["content"] is None
    assert len(assistant_msg["tool_calls"]) == 1
    assert assistant_msg["tool_calls"][0]["function"]["name"] == "list_available_data"

    call_id = assistant_msg["tool_calls"][0]["id"]
    sys_text, contents = _messages_to_gemini([
        {"role": "system", "content": "Be grounded."},
        {"role": "user", "content": "What data exists?"},
        assistant_msg,
        {"role": "tool", "tool_call_id": call_id, "content": '{"layers": 12}'},
    ])
    assert sys_text == "Be grounded."
    assert [c["role"] for c in contents] == ["user", "model", "user"]
    # Thought signature is preserved verbatim on the replayed model turn.
    assert contents[1]["parts"] == raw_parts
    assert contents[2]["parts"][0]["functionResponse"] == {
        "name": "list_available_data",
        "response": {"layers": 12},
    }
