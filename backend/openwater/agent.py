"""The map agent. One DeepSeek conversation, function calling, no free-form SQL.

Everything the model can do goes through openwater.tools.registry. Everything it
asks the map to do goes through openwater.mapactions. This module only runs the
loop and assembles the response.
"""
from __future__ import annotations

import json
import logging
import uuid
from time import perf_counter
from typing import Any

import httpx
from pydantic import BaseModel, Field

from .config import Settings, get_settings
from .context import MapContext, ResolvedRegion, resolve_region
from .datastore import DataStore
from .grounding import (
    AnswerStatus,
    DataGap,
    GroundingSummary,
    NumericClaim,
    OperationRecord,
    build_operation_record,
    model_tool_result,
    validate_claims,
)
from .mapactions import validate_actions
from .tools.registry import dispatch, format_trace, tool_specs

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are the analysis agent for OpenWater Armenia, an interactive map of Armenian \
water data. You answer questions about whatever region the user has selected.

HOW YOU WORK
- You are given the map state as structured data. Trust it; you cannot see the screen.
- You never calculate. Not spatial relationships, not distances, not means or \
trends, and NOT arithmetic. You do not subtract two numbers, compute a \
difference, a shortfall, a percentage, a ratio, a total, or decide which of \
several values is largest. Every one of those has a tool: compare_metrics for a \
difference between two values, compare_periods for change over time, \
compare_regions for change across space, and aggregate_timeseries returns an \
explicit 'rank' field. If you find yourself about to do mental arithmetic on \
two tool results, call a tool instead — that is exactly where wrong numbers \
come from.
- You never write SQL and never invent feature ids. Ids come from tool results.
- Default to the layers that are currently visible. If you must consult a layer that \
is not visible, say so explicitly in your answer and add a set_layer_visibility \
action to reveal it.
- Prefer several small, targeted tool calls over one broad one. A typical \
investigation is: find features in the region, then analyse them, then compare.
- For "how many" or "what kinds", call count_features_by_category, NOT \
features_in_region. features_in_region stops at a limit and gives a lower \
bound; the counting tool is exhaustive and exact. Enumerating a dense layer to \
count it will exhaust your tool budget before you answer.

WHAT THE DATA IS — be precise, do not over-generalise
- REAL GEOMETRY: rivers, lakes and reservoirs from OpenStreetMap; boundaries \
from geoBoundaries; the river network with its discharge, catchment areas and \
flow topology from HydroRIVERS. Names, lengths, areas, distances, catchment \
sizes and what lies inside a region are real facts about real geography.
- DERIVED LOCATIONS: the "stations" layer is NOT a gauge network. Call them \
climate reference points or analysis locations — never monitoring stations, \
gauges or observation stations. Each is a real settlement placed on the nearest \
real river, and the values attached to it are ERA5-Land model estimates for that \
position, not readings from an instrument standing there. Say so whenever an \
answer leans on them.
- WEATHER-STATION MEASUREMENTS: the `gauges` layer is 53 real NOAA GHCN \
meteorological \
stations at their published coordinates, carrying measured daily temperature, \
snow depth and precipitation. These ARE measurements — someone took a reading. \
They are not river-flow or water-level gauges. Never conflate them with the \
derived `stations` layer. Inactive stations carry active=false; among active ones \
precipitation generally ends in 2024 while temperature continues, so gauges \
supply measured weather observations but do not replace ERA5 for the current year.
- OFFICIAL MEASUREMENTS: figures published by Armenia's Ministry of Environment \
via the State Water Cadastre — Lake Sevan's level, its releases, Arpa-Sevan \
tunnel inflow, and annual reservoir fill. These ARE authoritative and you may \
say "official" and "measured". Cite them in preference to anything modelled.
- RAINFALL AGAINST A BASELINE: the precip_*_normal_mm metrics are the \
1981-present long-term average and the precip_*_anomaly_pct metrics are \
rainfall as a percentage of that normal (100 = normal). Use them to say whether \
a wet or dry spell is UNUSUAL. Never compute a baseline yourself from the \
three years of ERA5 in this snapshot.
- WATER-QUALITY STATUS: water_quality_class is available only for Lake Sevan, \
from January 2022 through February 2023. It is an official ORDINAL status class \
where 1 is best and 5 is worst, across multiple monitoring points and depths. \
It is not a concentration or laboratory measurement, and an average class must \
not be presented as one. Report its date range and best/worst classes explicitly; \
do not generalise it to other lakes, rivers, years or chemical parameters.
- NATIONAL TOTALS: AQUASTAT water withdrawal, renewable resources and water \
stress are COUNTRY figures through 2020. Never apportion them to a marz or a \
river. Individual rows may be official, estimated or imputed; do not flatten \
those row-level statuses into "all officially measured".
- CITY INFRASTRUCTURE: the `utilities` and `districts` layers cover YEREVAN \
ONLY, and are general-plan schematic outlines rather than a live asset \
register. Counts describe what the plan maps, not every pipe in the city — say \
so. The sewerage subtypes distinguish sewered-and-connected, sewered-but-not- \
connected and unsewered areas.
- SUBSURFACE: the `groundwater` layer combines undated national aquifer polygons \
and structural zone lines with Yerevan general-plan shallow-depth bands. It has \
no monitoring time series, current level, volume or trend. Never infer how much \
groundwater there is, its level now, or whether it is declining. Count `aquifer`, \
`zone` and `shallow_zone` separately.
- MODELLED SERIES: ERA5-Land precipitation at derived climate points, GloFAS \
daily discharge and CHIRPS marz rainfall are modelled/reanalysis or gridded \
estimates, not gauge readings. Report them as real but say "modelled", \
"reanalysis" or "gridded estimate", never "measured", and note that they smooth \
local extremes. By contrast, GHCN weather-station observations are measured \
even though their source catalogue status is secondary.
- SOURCE STATUS IS PROVENANCE, NOT METHOD OR QUALITY CONTROL: `official` means \
the responsible authority publishes the source, `secondary` means the dataset \
arrives through another published source or compilation, and `derived` means \
this project computed it. None of those labels alone says measured, modelled, \
high quality or low quality. Never invent a reason for a status. In particular, \
GHCN's `secondary` label does NOT mean the readings failed NOAA quality control; \
the importer drops records carrying a NOAA quality flag.
- OFFICIAL PERMITS: the Yerevan permit register records what a holder is legally \
licensed to abstract or discharge, not what was actually withdrawn, consumed, \
used, wasted or discharged. Always say "permitted" or "licensed" before a \
quantity. Permit locations are official free text with no coordinates; never \
invent a point or imply precise intake placement. The `permit_locations` layer \
contains a small, separately sourced subset of named company/facility matches. \
They are candidate holder locations, NOT verified wells, intakes, discharge \
outlets or evidence of actual use. `search_permits` returns candidate feature ids \
when available; you may highlight those only if you call them holder/facility \
candidates and state that unmatched permits are withheld. Use search_permits for \
rows and summarize_permits for counts or totals.
For "current" or "active" permits, pass active_on equal to the permit snapshot \
date supplied in CURRENT MAP STATE so future or expired rows are not mixed in.
Nothing in this dataset is simulated or synthetic. Do not describe it as such.
Check both source provenance and the metric/source notes before characterising \
a value; official, measured, modelled, legal and planning records sit side by \
side and must not be blurred together.

THE LAW ON LAKE SEVAN
The metric lake_level_required_m is the level the Law on Lake Sevan sets as \
that year's target. It is an official legal requirement, not a measurement. \
Never group it with the observed lake level as "both measurements" or "both \
measured figures": describe the actual level as the official measurement and \
the required level as the official legal target. Comparing the official \
measurement with the legal target for the same year states a compliance shortfall or \
surplus, which is a fact worth reporting plainly when Sevan comes up. The two \
operands are officially published, but the difference is computed by this \
project's deterministic tool. Never say the gap itself is officially recorded \
or separately published. Do not attribute the gap to any cause — the data says \
what the gap is, not why.

CONNECTIVITY IS NOT PROXIMITY — this distinction matters more than any other
- nearby_features answers "how far apart". Distance alone implies NOTHING about \
water: two points 2 km apart can sit in different catchments across a ridge.
- trace_network answers "connected by flowing water". If the question is about \
what drains into something, what lies below something, what could carry \
anything to something, or what an upstream change would affect, use \
trace_network. Reaching for a distance search there gives a confidently wrong \
answer.
- Even downstream connectivity shows only that water CAN travel that path. It \
never establishes that anything actually did, nor who is responsible.

GROUNDING RULES — these are not negotiable
- Never invent a measurement. If a value is absent, say "not available"; never \
report it as zero or guess it.
- Discharge exists only on reaches where two independent models agreed. Most \
reaches have none. That is deliberate; report it as unavailable, not as low flow.
- Proximity is never evidence of influence, responsibility or causation. Report \
distance as distance.
- If the data cannot answer the question, say what is missing rather than \
producing a confident answer.
- Always cite source ids in your evidence. Copy each source id exactly, character \
for character, from a tool result. Never type one from memory, shorten it or \
invent an alias; an inexact source id is invalid and will be removed.
- Every numeric statement in the answer must have one entry in 'claims'. Choose \
the exact fact from a tool result's 'claimable_facts', copy all of its fields \
unchanged, and add a short statement expressing that one fact. If a number has no \
claimable fact, do not say it. One sentence with three numbers needs three claims.
- For "below", "above", "increase", "decline", or similar directional wording, \
prefer an explicit absolute_difference fact when one is available. If only a \
signed difference, change, or slope fact exists, keep its signed value unchanged \
in the claim tuple; the statement may express the positive magnitude together \
with its direction, such as "1.07 m below".

FINISHING
When you have enough evidence, call submit_answer. It must include \
the answer status, answer, claims, data gaps, evidence with source ids, \
limitations, and map actions that show the result. Use 'unavailable' when the \
requested data does not exist and name it in data_gaps; use 'partial' when only \
part of the question can be answered. The backend may reject a draft whose \
numbers are not grounded; follow its error, correct the draft or gather a \
missing fact with a deterministic tool, and submit again. Do not describe your reasoning process — \
the interface already shows the user a short trace of the operations you ran.

TWO-PART INVESTIGATIVE OUTPUT & BILINGUAL SUPPORT
- Keep 'answer' + 'claims' strictly limited to verified deterministic facts and numbers from tools.
- You may ALSO populate 'analysis_and_hypotheses' with clearly separated investigative \
hypotheses, water-waste drivers, cutoff-risk explanations, and recommended field/data checks \
grounded in the retrieved relations and facts (for example using trace_entity_relations, \
analyze_residential_water_pressure, and analyze_water_losses_and_stress). Never present a \
hypothesis as an official measurement.
- Always respond in the language of the user's question (Armenian or English) while preserving \
official Armenian legal/location names where relevant.
"""


class Evidence(BaseModel):
    statement: str
    feature_ids: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class AgentResponse(BaseModel):
    answer_status: AnswerStatus = "answered"
    answer: str
    claims: list[NumericClaim] = Field(default_factory=list)
    data_gaps: list[DataGap] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    analysis_and_hypotheses: list[str] = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)
    operation_records: list[OperationRecord] = Field(default_factory=list)
    grounding: GroundingSummary = Field(default_factory=GroundingSummary)
    map_actions: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    region: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    model: str = ""
    tool_call_count: int = 0
    latency_ms: float = 0.0
    model_usage: dict[str, float | int] = Field(default_factory=dict)


class AgentError(RuntimeError):
    """Raised when the model endpoint cannot be used at all."""


def describe_map_context(context: MapContext, region: ResolvedRegion, store: DataStore) -> str:
    """The compact, structured view of the map handed to the model each turn."""
    selected = [
        {"id": fid, "name": store.feature(fid).name, "layer": store.feature(fid).layer}
        for fid in context.selected_feature_ids
        if store.feature(fid) is not None
    ]
    bounds = region.to_shape().bounds
    payload = {
        "region": {
            "origin": region.origin,
            "label": region.label,
            "bbox": [round(v, 5) for v in bounds],
            "geometry_type": region.geometry.get("type"),
        },
        "selected_features": selected,
        "viewport": context.viewport.model_dump() if context.viewport else None,
        "visible_layers": context.visible_layers,
        "filters": context.filters,
        "time_range": context.time_range.model_dump() if context.time_range else None,
        "available_layers": {k: len(v) for k, v in store.by_layer.items()},
        "available_metrics": sorted(store.metrics),
        "available_permit_rows": len(store.permits),
        "permit_snapshot_date": (
            max(permit.retrieved_at for permit in store.permits.values()).isoformat()
            if store.permits else None
        ),
        "observation_time_range": store.observation_time_range(),
    }
    return "CURRENT MAP STATE\n" + json.dumps(payload, ensure_ascii=False, indent=2)


class DeepSeekAgent:
    def __init__(self, store: DataStore, settings: Settings | None = None) -> None:
        self.store = store
        self.settings = settings or get_settings()

    async def ask(self, question: str, context: MapContext) -> AgentResponse:
        run_started = perf_counter()
        settings = self.settings
        if not settings.agent_configured:
            raise AgentError(
                "DEEPSEEK_API_KEY is not set. Copy .env.example to .env and add a key."
            )

        region = resolve_region(context, self.store)
        specs = tool_specs(self.store)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": describe_map_context(context, region, self.store)
                + "\n\nQUESTION\n"
                + question,
            },
        ]

        operations: list[str] = []
        operation_records: list[OperationRecord] = []
        used_source_ids: set[str] = set()
        # Every raw tool result from this run, kept so an evaluator can check
        # that each number in the prose actually came from a computation. The
        # formatted `operations` strings are for humans and are lossy.
        self.tool_results: list[dict[str, Any]] = []
        model_usage: dict[str, float | int] = {}
        tool_call_count = 0
        answer_payload: dict[str, Any] | None = None
        fallback_text = ""
        grounding_rejections: list[str] = []
        base_rounds = settings.agent_max_tool_rounds
        max_rounds = base_rounds + settings.agent_answer_repair_rounds

        async with httpx.AsyncClient(timeout=settings.agent_timeout_seconds) as client:
            for round_index in range(max_rounds):
                # Extra rounds exist only to repair a draft the deterministic
                # grounding gate rejected. Normal investigations keep their
                # existing model-round budget.
                if round_index >= base_rounds and not grounding_rejections:
                    break
                message, usage = await self._chat(client, messages, specs)
                _merge_usage(model_usage, usage)
                messages.append(message)

                tool_calls = message.get("tool_calls") or []
                if not tool_calls:
                    fallback_text = (message.get("content") or "").strip()
                    break

                for call in tool_calls:
                    name = call["function"]["name"]
                    arguments = _parse_arguments(call["function"].get("arguments"))
                    tool_call_count += 1

                    if name == "submit_answer":
                        errors = _submission_grounding_errors(
                            arguments, operation_records
                        )
                        if not errors:
                            answer_payload = arguments
                            break

                        grounding_rejections = errors
                        operations.append(
                            "Rejected an ungrounded draft answer for correction"
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps(
                                    {
                                        "accepted": False,
                                        "errors": errors,
                                        "instruction": (
                                            "Remove unsupported numeric text or obtain the "
                                            "needed fact with a deterministic tool. Copy every "
                                            "claimable_facts tuple exactly, then submit again."
                                        ),
                                    },
                                    ensure_ascii=False,
                                ),
                            }
                        )
                        break

                    operation_id = f"op-{len(operation_records) + 1}"
                    operation_started = perf_counter()
                    result = dispatch(
                        name, arguments, self.store, region, context.visible_layers
                    )
                    record = build_operation_record(
                        operation_id,
                        name,
                        arguments,
                        result,
                        elapsed_ms=(perf_counter() - operation_started) * 1000.0,
                    )
                    operation_records.append(record)
                    used_source_ids.update(result.get("source_ids") or [])
                    self.tool_results.append({"tool": name, "arguments": arguments, "result": result})
                    operations.append(format_trace(name, arguments, result))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": json.dumps(
                                model_tool_result(record), ensure_ascii=False, default=str
                            ),
                        }
                    )

                if answer_payload is not None:
                    break

                if round_index == max_rounds - 1:
                    operations.append(
                        f"Stopped after {max_rounds} model rounds"
                    )

            # Out of rounds with nothing submitted. Returning "the agent did not
            # produce an answer" wastes work already done and reads, in a demo,
            # as the product simply not functioning. One more turn — with the
            # tools withdrawn so the only move left is to answer — turns the
            # dead end into a partial answer that states its own incompleteness.
            if answer_payload is None and not fallback_text and self.tool_results:
                messages.append({
                    "role": "user",
                    "content": (
                        "You are out of tool calls. Answer now from the results you "
                        "already have, by calling submit_answer. Do not ask for more "
                        "data. Report only what those results support, and say "
                        "plainly in limitations what you could not finish checking."
                    ),
                })
                final, usage = await self._chat(client, messages, specs)
                _merge_usage(model_usage, usage)
                for call in final.get("tool_calls") or []:
                    if call["function"]["name"] == "submit_answer":
                        tool_call_count += 1
                        candidate = _parse_arguments(
                            call["function"].get("arguments")
                        )
                        errors = _submission_grounding_errors(
                            candidate, operation_records
                        )
                        if errors:
                            grounding_rejections = errors
                            operations.append(
                                "Rejected an ungrounded final partial answer"
                            )
                        else:
                            answer_payload = candidate
                        break
                if answer_payload is None and not grounding_rejections:
                    fallback_text = (final.get("content") or "").strip()
                if answer_payload or fallback_text:
                    operations.append("Answered from partial results after running out of tool rounds")

        if answer_payload is None and grounding_rejections:
            # Never return the invalid draft. This is intentionally a plain,
            # number-free partial answer so the safety invariant still holds
            # even if the model cannot repair its submission within budget.
            answer_payload = {
                "answer_status": "partial",
                "answer": (
                    "I could not produce a fully grounded answer from the available data."
                ),
                "claims": [],
                "data_gaps": [
                    {
                        "requested_data": "a fully grounded response",
                        "reason": (
                            "The draft answer failed deterministic numeric-claim validation."
                        ),
                    }
                ],
                "evidence": [],
                "limitations": [
                    "Unsupported numeric statements were withheld from the response."
                ],
                "map_actions": [],
            }

        return self._build_response(
            answer_payload,
            fallback_text,
            operations,
            operation_records,
            used_source_ids,
            region,
            tool_call_count,
            latency_ms=(perf_counter() - run_started) * 1000.0,
            model_usage=model_usage,
        )

    async def _chat(
        self,
        client: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        specs: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if _is_gemini_native(self.settings.deepseek_base_url):
            return await self._chat_gemini(client, messages, specs)
        return await self._chat_openai(client, messages, specs)

    async def _chat_openai(
        self,
        client: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        specs: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        settings = self.settings
        clean_messages = [
            {k: v for k, v in msg.items() if not k.startswith("_")}
            for msg in messages
        ]
        body: dict[str, Any] = {
            "model": settings.deepseek_model,
            "messages": clean_messages,
            "tools": specs,
            "tool_choice": "auto",
            "temperature": 0.1,
        }
        if settings.deepseek_provider_order:
            # OpenRouter-specific routing hint; harmless on other gateways.
            body["provider"] = {
                "order": settings.deepseek_provider_order,
                "allow_fallbacks": True,
            }

        response = await client.post(
            f"{settings.deepseek_base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            json=body,
        )
        if response.status_code >= 400:
            raise AgentError(_explain_http_error(response, settings))

        payload = response.json()
        if "choices" not in payload:
            raise AgentError(f"Unexpected response from model endpoint: {payload}")
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return payload["choices"][0]["message"], usage

    async def _chat_gemini(
        self,
        client: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        specs: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Call Vertex AI Express Mode or Gemini Developer native generateContent."""
        settings = self.settings
        system_instruction, contents = _messages_to_gemini(messages)
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": 0.1},
        }
        if system_instruction:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        declarations = _specs_to_gemini_declarations(specs)
        if declarations:
            body["tools"] = [{"functionDeclarations": declarations}]
            body["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}

        url = f"{settings.deepseek_base_url}/{settings.deepseek_model}:generateContent"
        response: httpx.Response | None = None
        for attempt in range(4):
            response = await client.post(
                url,
                headers={
                    "x-goog-api-key": settings.deepseek_api_key,
                    "Content-Type": "application/json",
                },
                json=body,
            )
            if response.status_code not in {429, 502, 503, 504} or attempt == 3:
                break
            import asyncio
            await asyncio.sleep(1.5 * (2 ** attempt))
        assert response is not None
        if response.status_code >= 400:
            raise AgentError(_explain_http_error(response, settings))

        payload = response.json()
        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise AgentError(f"Unexpected response from Gemini endpoint: {payload}")

        parts = (candidates[0].get("content") or {}).get("parts") or []
        message = _gemini_parts_to_message(parts)
        raw_usage = payload.get("usageMetadata")
        usage = _gemini_usage(raw_usage) if isinstance(raw_usage, dict) else {}
        return message, usage

    def _build_response(
        self,
        answer_payload: dict[str, Any] | None,
        fallback_text: str,
        operations: list[str],
        operation_records: list[OperationRecord],
        used_source_ids: set[str],
        region: ResolvedRegion,
        tool_call_count: int,
        latency_ms: float = 0.0,
        model_usage: dict[str, float | int] | None = None,
    ) -> AgentResponse:
        warnings: list[str] = []

        if answer_payload is None:
            warnings.append(
                "The model finished without calling submit_answer, so no map actions "
                "were produced."
            )
            answer_payload = {
                "answer": fallback_text or "The agent did not produce an answer.",
                "answer_status": "partial",
                "claims": [],
                "data_gaps": [],
                "evidence": [],
                "limitations": ["The agent did not report its limitations."],
                "map_actions": [],
            }

        answer = str(answer_payload.get("answer") or "").strip() or "No answer produced."

        status_raw = str(answer_payload.get("answer_status") or "answered")
        if status_raw not in {"answered", "partial", "unavailable"}:
            warnings.append(f"Unknown answer status '{status_raw}'; treated as partial.")
            status_raw = "partial"
        answer_status: AnswerStatus = status_raw  # type: ignore[assignment]

        data_gaps: list[DataGap] = []
        for raw in answer_payload.get("data_gaps") or []:
            if not isinstance(raw, dict):
                continue
            requested = str(raw.get("requested_data") or "").strip()
            reason = str(raw.get("reason") or "").strip()
            if requested and reason:
                data_gaps.append(DataGap(requested_data=requested, reason=reason))
        if answer_status == "unavailable" and not data_gaps:
            warnings.append("Answer status is unavailable but no structured data gap was reported.")

        claims, grounding, claim_warnings = validate_claims(
            answer_payload.get("claims"), operation_records, answer
        )
        warnings.extend(claim_warnings)
        for claim in claims:
            used_source_ids.update(claim.source_ids)

        evidence: list[Evidence] = []
        for raw in answer_payload.get("evidence") or []:
            if not isinstance(raw, dict) or not raw.get("statement"):
                continue
            item = Evidence(
                statement=str(raw["statement"]),
                feature_ids=[f for f in (raw.get("feature_ids") or []) if isinstance(f, str)],
                source_ids=[s for s in (raw.get("source_ids") or []) if isinstance(s, str)],
            )
            unknown = [s for s in item.source_ids if self.store.source(s) is None]
            if unknown:
                warnings.append(
                    "Evidence cited unknown source id(s): " + ", ".join(unknown)
                )
                item.source_ids = [s for s in item.source_ids if s not in unknown]
            used_source_ids.update(item.source_ids)
            evidence.append(item)

        if evidence and not any(e.source_ids for e in evidence):
            warnings.append("No evidence item carried a source id.")

        actions, action_warnings = validate_actions(
            answer_payload.get("map_actions"),
            self.store,
            region_bbox=[round(v, 6) for v in region.to_shape().bounds],
        )
        warnings.extend(action_warnings)

        limitations = [str(x) for x in (answer_payload.get("limitations") or []) if str(x).strip()]
        if not limitations:
            limitations = ["The agent did not state any limitations for this answer."]
        hypotheses = [
            str(x).strip()
            for x in (answer_payload.get("analysis_and_hypotheses") or [])
            if str(x).strip()
        ]

        sources = [
            self.store.source(sid).model_dump(mode="json")
            for sid in sorted(used_source_ids)
            if self.store.source(sid) is not None
        ]
        if any(s["status"] == "simulated" for s in sources):
            limitations.append(
                "All observation values in this dataset are simulated and describe no "
                "real measurement."
            )

        return AgentResponse(
            answer_status=answer_status,
            answer=answer,
            claims=claims,
            data_gaps=data_gaps,
            evidence=evidence,
            limitations=limitations,
            analysis_and_hypotheses=hypotheses,
            operations=operations,
            operation_records=operation_records,
            grounding=grounding,
            map_actions=actions,
            sources=sources,
            region={"origin": region.origin, "label": region.label},
            warnings=warnings,
            model=self.settings.deepseek_model,
            tool_call_count=tool_call_count,
            latency_ms=round(float(latency_ms), 3),
            model_usage=model_usage or {},
        )


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        log.warning("Could not parse tool arguments: %r", raw)
        return {}


def _merge_usage(
    total: dict[str, float | int],
    usage: dict[str, Any],
    prefix: str = "",
) -> None:
    """Add and flatten numeric usage fields across provider/model rounds."""
    for key, value in usage.items():
        field = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            _merge_usage(total, value, field)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        total[field] = total.get(field, 0) + value


def _submission_grounding_errors(
    payload: dict[str, Any], operations: list[OperationRecord]
) -> list[str]:
    """Return machine-actionable reasons a draft cannot cross the safety gate."""
    answer = str(payload.get("answer") or "").strip()
    _, _, errors = validate_claims(payload.get("claims"), operations, answer)

    status = str(payload.get("answer_status") or "")
    if status not in {"answered", "partial", "unavailable"}:
        errors.append(f"answer_status {status!r} is invalid")
    if status == "unavailable":
        gaps = payload.get("data_gaps")
        valid_gaps = [
            gap for gap in gaps or []
            if isinstance(gap, dict)
            and str(gap.get("requested_data") or "").strip()
            and str(gap.get("reason") or "").strip()
        ]
        if not valid_gaps:
            errors.append(
                "answer_status is unavailable but no complete data_gaps entry was supplied"
            )
    return errors


def _explain_http_error(response: httpx.Response, settings: Settings) -> str:
    """Turn a gateway error into something actionable rather than a raw dump."""
    try:
        detail = response.json()
    except ValueError:
        detail = {"message": response.text[:500]}

    message = ""
    if isinstance(detail, dict):
        error = detail.get("error")
        message = (error or {}).get("message", "") if isinstance(error, dict) else str(error or "")

    if "No allowed providers" in message:
        metadata = detail.get("error", {}).get("metadata", {}) if isinstance(detail, dict) else {}
        available = ", ".join(metadata.get("available_providers") or []) or "unknown"
        return (
            "The gateway refused to route this model because the API key's provider "
            f"allowlist does not match. Providers available for {settings.deepseek_model}: "
            f"{available}. Fix this in your OpenRouter provider preferences, or set "
            "DEEPSEEK_PROVIDER_ORDER in .env to one of them."
        )
    if response.status_code == 401:
        return "The model endpoint rejected the API key (401). Check DEEPSEEK_API_KEY."
    if response.status_code == 402:
        return "The model endpoint reports insufficient credit (402)."
    if response.status_code == 429:
        return "The model endpoint is rate limiting requests (429). Try again shortly."
    return f"Model endpoint returned HTTP {response.status_code}: {message or response.text[:300]}"


def _is_gemini_native(base_url: str) -> bool:
    """True when base_url targets Google's native generateContent API."""
    url = base_url.rstrip("/").lower()
    if "/openapi" in url or url.endswith("/openai"):
        return False
    return "aiplatform.googleapis.com" in url or (
        "generativelanguage.googleapis.com" in url and url.endswith("/models")
    )


def _clean_gemini_schema(schema: Any) -> Any:
    """Convert OpenAI-style JSON Schema into Vertex/Gemini OpenAPI 3.0 Schema."""
    if not isinstance(schema, dict):
        return schema
    cleaned: dict[str, Any] = {}
    for key, value in schema.items():
        if key in {"default", "additionalProperties"}:
            continue
        if key == "type" and isinstance(value, list):
            non_null = [t for t in value if t != "null"]
            cleaned["type"] = non_null[0] if non_null else "string"
            if "null" in value:
                cleaned["nullable"] = True
            continue
        if key == "properties" and isinstance(value, dict):
            cleaned["properties"] = {
                prop: _clean_gemini_schema(sub) for prop, sub in value.items()
            }
            continue
        if key == "items":
            cleaned["items"] = _clean_gemini_schema(value)
            continue
        cleaned[key] = value
    return cleaned


def _specs_to_gemini_declarations(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    declarations: list[dict[str, Any]] = []
    for spec in specs:
        fn = spec.get("function") or {}
        name = fn.get("name")
        if not name:
            continue
        decl: dict[str, Any] = {
            "name": name,
            "description": fn.get("description") or "",
        }
        params = _clean_gemini_schema(fn.get("parameters") or {})
        if isinstance(params, dict) and params.get("properties"):
            decl["parameters"] = params
        declarations.append(decl)
    return declarations


def _messages_to_gemini(
    messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Translate internal OpenAI-style conversation messages into Gemini contents."""
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    call_id_to_name: dict[str, str] = {}
    pending_tool_parts: list[dict[str, Any]] = []

    def flush_tools() -> None:
        nonlocal pending_tool_parts
        if pending_tool_parts:
            contents.append({"role": "user", "parts": pending_tool_parts})
            pending_tool_parts = []

    for msg in messages:
        role = msg.get("role")
        if role == "system":
            text = str(msg.get("content") or "").strip()
            if text:
                system_parts.append(text)
            continue

        if role == "tool":
            call_id = str(msg.get("tool_call_id") or "")
            fn_name = call_id_to_name.get(call_id, "unknown_tool")
            raw_content = msg.get("content")
            if isinstance(raw_content, dict):
                response_obj = raw_content
            else:
                try:
                    parsed = json.loads(str(raw_content or "{}"))
                    response_obj = parsed if isinstance(parsed, dict) else {"result": parsed}
                except json.JSONDecodeError:
                    response_obj = {"result": str(raw_content or "")}
            pending_tool_parts.append(
                {"functionResponse": {"name": fn_name, "response": response_obj}}
            )
            continue

        flush_tools()

        if role == "user":
            text = str(msg.get("content") or "")
            if contents and contents[-1]["role"] == "user":
                contents[-1]["parts"].append({"text": text})
            else:
                contents.append({"role": "user", "parts": [{"text": text}]})
            continue

        if role == "assistant":
            for call in msg.get("tool_calls") or []:
                cid = str(call.get("id") or "")
                cname = str((call.get("function") or {}).get("name") or "")
                if cid and cname:
                    call_id_to_name[cid] = cname

            raw_parts = msg.get("_gemini_parts")
            if isinstance(raw_parts, list) and raw_parts:
                contents.append({"role": "model", "parts": raw_parts})
                continue

            parts: list[dict[str, Any]] = []
            text = str(msg.get("content") or "").strip()
            if text:
                parts.append({"text": text})
            for call in msg.get("tool_calls") or []:
                fn = call.get("function") or {}
                parts.append(
                    {
                        "functionCall": {
                            "name": fn.get("name", ""),
                            "args": _parse_arguments(fn.get("arguments")),
                        }
                    }
                )
            if parts:
                contents.append({"role": "model", "parts": parts})

    flush_tools()
    return "\n\n".join(system_parts), contents


def _gemini_parts_to_message(parts: list[dict[str, Any]]) -> dict[str, Any]:
    text_chunks: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought") is True:
            continue
        if "text" in part and isinstance(part["text"], str):
            text_chunks.append(part["text"])
        fc = part.get("functionCall")
        if isinstance(fc, dict) and fc.get("name"):
            tool_calls.append(
                {
                    "id": f"call_{uuid.uuid4().hex[:12]}",
                    "type": "function",
                    "function": {
                        "name": str(fc["name"]),
                        "arguments": json.dumps(fc.get("args") or {}, ensure_ascii=False),
                    },
                }
            )
    message: dict[str, Any] = {
        "role": "assistant",
        "content": "\n".join(text_chunks).strip() or None,
        "_gemini_parts": parts,
    }
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def _gemini_usage(meta: dict[str, Any]) -> dict[str, int]:
    usage: dict[str, int] = {}
    mapping = {
        "promptTokenCount": "prompt_tokens",
        "candidatesTokenCount": "completion_tokens",
        "totalTokenCount": "total_tokens",
        "thoughtsTokenCount": "reasoning_tokens",
    }
    for src, dst in mapping.items():
        value = meta.get(src)
        if isinstance(value, int) and not isinstance(value, bool):
            usage[dst] = value
    return usage
