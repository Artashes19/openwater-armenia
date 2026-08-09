"""The map agent. One DeepSeek conversation, function calling, no free-form SQL.

Everything the model can do goes through openwater.tools.registry. Everything it
asks the map to do goes through openwater.mapactions. This module only runs the
loop and assembles the response.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from pydantic import BaseModel, Field

from .config import Settings, get_settings
from .context import MapContext, ResolvedRegion, resolve_region
from .datastore import DataStore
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
- NATIONAL TOTALS: AQUASTAT water withdrawal, renewable resources and water \
stress are COUNTRY figures. Never apportion them to a marz or a river.
- CITY INFRASTRUCTURE: the `utilities` and `districts` layers cover YEREVAN \
ONLY, and are general-plan schematic outlines rather than a live asset \
register. Counts describe what the plan maps, not every pipe in the city — say \
so. The sewerage subtypes distinguish sewered-and-connected, sewered-but-not- \
connected and unsewered areas.
- SUBSURFACE: the `groundwater` layer says WHERE groundwater is and what rock \
holds it. It carries no level, volume or trend, and it is undated. Never infer \
how much groundwater there is, or whether it is declining, from it. Its \
`aquifer` polygons and `zone` boundary lines are different things and must not \
be counted together.
- REAL BUT MODELLED: precipitation (ERA5-Land reanalysis) and daily discharge \
(GloFAS). Physical model output constrained by observations, not gauge \
readings. Legitimate evidence about real conditions — report them as real — but \
say "modelled" or "reanalysis", never "measured", and note that they smooth \
local extremes.
Nothing in this dataset is simulated or synthetic. Do not describe it as such.
Check a value's source status before characterising it; official and modelled \
values sit side by side and must not be blurred together.

THE LAW ON LAKE SEVAN
The metric lake_level_required_m is the level the Law on Lake Sevan sets as \
that year's target. It is an official legal requirement, not a measurement. \
Never group it with the observed lake level as "both measurements" or "both \
measured figures": describe the actual level as the official measurement and \
the required level as the official legal target. Comparing the two \
against lake_level_m for the same year states a compliance shortfall or \
surplus, which is a fact worth reporting plainly when Sevan comes up. Do not \
attribute the gap to any cause — the data says what the gap is, not why.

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

FINISHING
When you have enough evidence, call submit_answer exactly once. It must include \
the answer, the evidence with source ids, the limitations, and the map actions \
that show the result. Do not describe your reasoning process — the interface \
already shows the user a short trace of the operations you ran.
"""


class Evidence(BaseModel):
    statement: str
    feature_ids: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class AgentResponse(BaseModel):
    answer: str
    evidence: list[Evidence] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)
    map_actions: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    region: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    model: str = ""
    tool_call_count: int = 0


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
        "observation_time_range": store.observation_time_range(),
    }
    return "CURRENT MAP STATE\n" + json.dumps(payload, ensure_ascii=False, indent=2)


class DeepSeekAgent:
    def __init__(self, store: DataStore, settings: Settings | None = None) -> None:
        self.store = store
        self.settings = settings or get_settings()

    async def ask(self, question: str, context: MapContext) -> AgentResponse:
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
        used_source_ids: set[str] = set()
        # Every raw tool result from this run, kept so an evaluator can check
        # that each number in the prose actually came from a computation. The
        # formatted `operations` strings are for humans and are lossy.
        self.tool_results: list[dict[str, Any]] = []
        tool_call_count = 0
        answer_payload: dict[str, Any] | None = None
        fallback_text = ""

        async with httpx.AsyncClient(timeout=settings.agent_timeout_seconds) as client:
            for round_index in range(settings.agent_max_tool_rounds):
                message = await self._chat(client, messages, specs)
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
                        answer_payload = arguments
                        break

                    result = dispatch(
                        name, arguments, self.store, region, context.visible_layers
                    )
                    used_source_ids.update(result.get("source_ids") or [])
                    self.tool_results.append({"tool": name, "arguments": arguments, "result": result})
                    operations.append(format_trace(name, arguments, result))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                    )

                if answer_payload is not None:
                    break

                if round_index == settings.agent_max_tool_rounds - 1:
                    operations.append(
                        f"Stopped after {settings.agent_max_tool_rounds} tool rounds"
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
                final = await self._chat(client, messages, specs)
                for call in final.get("tool_calls") or []:
                    if call["function"]["name"] == "submit_answer":
                        answer_payload = _parse_arguments(call["function"].get("arguments"))
                        tool_call_count += 1
                        break
                if answer_payload is None:
                    fallback_text = (final.get("content") or "").strip()
                if answer_payload or fallback_text:
                    operations.append("Answered from partial results after running out of tool rounds")

        return self._build_response(
            answer_payload, fallback_text, operations, used_source_ids, region, tool_call_count
        )

    async def _chat(
        self,
        client: httpx.AsyncClient,
        messages: list[dict[str, Any]],
        specs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        settings = self.settings
        body: dict[str, Any] = {
            "model": settings.deepseek_model,
            "messages": messages,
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
        return payload["choices"][0]["message"]

    def _build_response(
        self,
        answer_payload: dict[str, Any] | None,
        fallback_text: str,
        operations: list[str],
        used_source_ids: set[str],
        region: ResolvedRegion,
        tool_call_count: int,
    ) -> AgentResponse:
        warnings: list[str] = []

        if answer_payload is None:
            warnings.append(
                "The model finished without calling submit_answer, so no map actions "
                "were produced."
            )
            answer_payload = {
                "answer": fallback_text or "The agent did not produce an answer.",
                "evidence": [],
                "limitations": ["The agent did not report its limitations."],
                "map_actions": [],
            }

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
            answer=str(answer_payload.get("answer") or "").strip() or "No answer produced.",
            evidence=evidence,
            limitations=limitations,
            operations=operations,
            map_actions=actions,
            sources=sources,
            region={"origin": region.origin, "label": region.label},
            warnings=warnings,
            model=self.settings.deepseek_model,
            tool_call_count=tool_call_count,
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
