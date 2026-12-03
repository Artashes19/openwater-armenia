"""Tool schemas exposed to the agent, and the dispatcher that runs them.

Two grounding rules are enforced here rather than trusted to the model:

  * the model never supplies geometry — it names the current region or an
    existing feature id, and the dispatcher resolves that to real geometry;
  * the model never performs a spatial or statistical calculation itself — it
    only chooses which deterministic function to run.
"""
from __future__ import annotations

from typing import Any, Callable

from shapely.geometry import mapping

from ..context import ResolvedRegion
from ..datastore import LAYER_FILES, DataStore
from . import governance, network, permits, relations, spatial, timeseries, urban_water

# Derived from the datastore's layer table, never written out by hand. This
# list was previously duplicated here, and adding a layer silently left the
# agent unable to name it: map actions against the new layer were dropped as
# "unknown layer" even though the data had loaded.
LAYER_ENUM = list(LAYER_FILES)

_REGION_DESC = (
    "Which area to analyse. Use 'current' for the region the user has selected "
    "on the map (this is almost always what you want). Otherwise pass the id of "
    "an existing feature, such as an administrative area or a lake."
)


def tool_specs(store: DataStore) -> list[dict[str, Any]]:
    """OpenAI-style function definitions. Metric enum comes from real data."""
    metric_keys = sorted(store.metrics) or ["discharge_m3s"]
    source_ids = sorted(store.sources)

    return [
        {
            "type": "function",
            "function": {
                "name": "list_available_data",
                "description": (
                    "Inventory of what exists: layers and their feature counts, "
                    "metrics, the observation time range, and the provenance status "
                    "of every source. Call this first when the user asks what can or "
                    "cannot be concluded, or when you are unsure whether data exists."
                ),
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "features_in_region",
                "description": (
                    "List features whose geometry intersects a region. Returns for "
                    "each feature its id, name, layer and source id, plus the length "
                    "or area that falls inside the region."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "region": {"type": "string", "description": _REGION_DESC, "default": "current"},
                        "layers": {
                            "type": "array",
                            "items": {"type": "string", "enum": LAYER_ENUM},
                            "description": (
                                "Layers to include. Defaults to the layers currently "
                                "visible on the map. Only widen this if the question "
                                "requires it, and say so in your answer."
                            ),
                        },
                        "limit": {"type": "integer", "default": 200},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "count_features_by_category",
                "description": (
                    "Count features in a region, grouped by layer and by one of "
                    "their properties, with total length and area per group. "
                    "USE THIS INSTEAD OF features_in_region whenever the question "
                    "is 'how many' or 'what kinds', especially on dense layers "
                    "like utilities or groundwater. It is exhaustive and never "
                    "truncates, so the counts are exact; features_in_region stops "
                    "at a limit and can only give a lower bound. Group by "
                    "'subtype' for utilities and groundwater, 'kind' or "
                    "'admin_level' elsewhere."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "region": {"type": "string", "description": _REGION_DESC, "default": "current"},
                        "layers": {
                            "type": "array",
                            "items": {"type": "string", "enum": LAYER_ENUM},
                            "description": "Layers to include. Defaults to the visible layers.",
                        },
                        "group_by": {
                            "type": "string",
                            "default": "subtype",
                            "description": (
                                "Feature property to group by. 'subtype' separates "
                                "water mains from sewers from fountains, and aquifers "
                                "from groundwater zone lines."
                            ),
                        },
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "nearby_features",
                "description": (
                    "Find features of one layer within a straight-line distance of "
                    "features of another layer (or of specific features). Use this "
                    "for questions like 'reservoirs within 10 km of a station'."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_layers": {
                            "type": "array",
                            "items": {"type": "string", "enum": LAYER_ENUM},
                            "description": "The layer(s) you want returned, e.g. ['reservoirs'].",
                        },
                        "radius_m": {"type": "number", "description": "Search radius in metres."},
                        "near_layers": {
                            "type": "array",
                            "items": {"type": "string", "enum": LAYER_ENUM},
                            "description": "Reference layer(s) to measure from, e.g. ['stations'].",
                        },
                        "near_feature_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Specific reference feature ids, instead of near_layers.",
                        },
                        "region": {"type": "string", "description": _REGION_DESC, "default": "current"},
                        "limit": {"type": "integer", "default": 200},
                    },
                    "required": ["target_layers", "radius_m"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "trace_network",
                "description": (
                    "Follow the river network upstream or downstream from a feature "
                    "and report what is hydrologically connected to it. Use this — "
                    "not nearby_features — whenever the question is about what "
                    "drains into something, what lies below something, or what could "
                    "affect what. Distance says nothing about hydrological "
                    "connection; this does. Also returns the real upstream "
                    "catchment area of the starting point."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "feature_id": {
                            "type": "string",
                            "description": "Any feature id: a station, reservoir, lake or reach.",
                        },
                        "direction": {
                            "type": "string",
                            "enum": ["upstream", "downstream"],
                            "default": "upstream",
                        },
                        "include_layers": {
                            "type": "array",
                            "items": {"type": "string", "enum": LAYER_ENUM},
                            "description": "Which other layers to report along the flow path.",
                        },
                        "max_reaches": {"type": "integer", "default": 150},
                    },
                    "required": ["feature_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "feature_details",
                "description": (
                    "Full attributes, size, centroid, available metrics and source "
                    "metadata for specific features."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "feature_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["feature_ids"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "aggregate_timeseries",
                "description": (
                    "Mean/min/max and linear trend of one metric per feature over a "
                    "time window. Features with no data are reported as unavailable, "
                    "never as zero."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "feature_ids": {"type": "array", "items": {"type": "string"}},
                        "metric": {"type": "string", "enum": metric_keys},
                        "start": {"type": "string", "description": "ISO date, inclusive. Optional."},
                        "end": {"type": "string", "description": "ISO date, inclusive. Optional."},
                    },
                    "required": ["feature_ids", "metric"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compare_periods",
                "description": (
                    "Compare a recent window against the window immediately before "
                    "it, per feature, and classify each as decline, increase, stable "
                    "or not comparable. Results are sorted with the largest declines "
                    "first. Use this for 'which stations declined recently'."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "feature_ids": {"type": "array", "items": {"type": "string"}},
                        "metric": {"type": "string", "enum": metric_keys},
                        "period_days": {
                            "type": "integer",
                            "default": 30,
                            "description": "Length of each window. Windows run backwards from the latest observation.",
                        },
                    },
                    "required": ["feature_ids", "metric"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compare_metrics",
                "description": (
                    "Compare two individual values and get the difference. Use this "
                    "whenever an answer needs a gap, shortfall, surplus or difference "
                    "between two numbers — for example a lake's level against the "
                    "level the law requires, or one reservoir against another. "
                    "You must NEVER subtract, divide or percentage two numbers "
                    "yourself; call this and report what it returns. Pass explicit "
                    "dates on both sides whenever the comparison is about a "
                    "particular year — omitting them takes the latest value on each "
                    "side independently, which can silently compare different years. "
                    "Check 'dates_aligned' in the result before describing it as a "
                    "comparison."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "left_feature_id": {"type": "string"},
                        "left_metric": {"type": "string", "enum": metric_keys},
                        "right_feature_id": {"type": "string"},
                        "right_metric": {"type": "string", "enum": metric_keys},
                        "left_date": {
                            "type": "string",
                            "description": "ISO date. Omit to use the most recent value.",
                        },
                        "right_date": {
                            "type": "string",
                            "description": "ISO date. Omit to use the most recent value.",
                        },
                        "tolerance_days": {
                            "type": "integer",
                            "default": 31,
                            "description": "How far from the requested date a value may be.",
                        },
                    },
                    "required": [
                        "left_feature_id", "left_metric",
                        "right_feature_id", "right_metric",
                    ],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compare_regions",
                "description": "Compare one metric between two regions over the same time window.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "region_a": {"type": "string", "description": _REGION_DESC},
                        "region_b": {"type": "string", "description": _REGION_DESC},
                        "metric": {"type": "string", "enum": metric_keys},
                        "layers": {
                            "type": "array",
                            "items": {"type": "string", "enum": LAYER_ENUM},
                            "description": "Which features carry the metric. Usually ['stations'].",
                        },
                        "start": {"type": "string"},
                        "end": {"type": "string"},
                    },
                    "required": ["region_a", "region_b", "metric"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_permits",
                "description": (
                    "Search official water-use permit rows whose abstraction-location "
                    "text identifies Yerevan. Use this to list permit holders, purposes, "
                    "resources, validity dates or licensed quantities. A permit quantity "
                    "is NOT actual withdrawal or consumption. Permit locations are "
                    "text-only. Some rows return separately sourced candidate holder/"
                    "facility feature ids; those are not verified intake points."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "holder_query": {"type": "string"},
                        "purpose_query": {"type": "string"},
                        "resource_type_query": {"type": "string"},
                        "active_on": {
                            "type": "string",
                            "description": "Optional ISO date; return permits active on that date.",
                        },
                        "limit": {"type": "integer", "default": 50},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "summarize_permits",
                "description": (
                    "Deterministically count and total registered Yerevan permit rows, "
                    "optionally grouped by purpose, resource type, basin, holder, intake "
                    "location or permit type. Totals are licensed maxima, NEVER actual use."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "group_by": {
                            "type": "string",
                            "enum": sorted(permits.GROUPABLE),
                            "default": "purpose",
                        },
                        "holder_query": {"type": "string"},
                        "purpose_query": {"type": "string"},
                        "resource_type_query": {"type": "string"},
                        "active_on": {
                            "type": "string",
                            "description": "Optional ISO date; summarize permits active on that date.",
                        },
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "trace_entity_relations",
                "description": (
                    "Walk the explicit typed entity_relations graph (flows_into, drains_to, "
                    "feeds, transfers_to, connected_river, located_in, nearby_supply_infrastructure) "
                    "from any feature id up to max_depth hops. Use this to show where water from a "
                    "reservoir or lake is directed, trace inter-basin transfers like the Arpa-Sevan "
                    "tunnel, or inspect infrastructure and districts connected to a development."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "entity_id": {"type": "string", "description": "Starting feature id."},
                        "direction": {
                            "type": "string",
                            "enum": ["outgoing", "incoming", "both"],
                            "default": "both",
                        },
                        "relation_types": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional filter on relation_type values.",
                        },
                        "max_depth": {"type": "integer", "default": 3},
                        "official_only": {"type": "boolean", "default": False},
                    },
                    "required": ["entity_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "analyze_residential_water_pressure",
                "description": (
                    "Analyze verified 2020-2026 Yerevan multi-apartment residential developments "
                    "(such as Defanse Housing in Ajapnyak), their SNiP/Armstat norm-based water "
                    "demand estimates, district totals, share of Yerevan's official drinking water "
                    "use, and Veolia Djur water-cutoff risk levels. Always label demand as a "
                    "norm-based engineering estimate, never metered usage."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "district_query": {
                            "type": "string",
                            "description": "Optional district or development name filter (EN or HY).",
                        },
                        "min_year": {"type": "integer", "default": 2020},
                        "max_year": {"type": "integer", "default": 2026},
                        "cutoff_risk": {
                            "type": "string",
                            "enum": ["high", "elevated", "moderate", "low"],
                        },
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "analyze_water_losses_and_stress",
                "description": (
                    "Return official Armstat per-marz water abstraction, consumption, transit losses "
                    "(mln m3 and %), and Yerevan per-district cutoff-risk, residential construction "
                    "demand, Cadastre groundwater permits, and sewerage service-gap counts. Use this "
                    "for water-waste hotspots (>40-65% losses) and regional cutoff-risk questions."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "year": {"type": "integer", "default": 2023},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "simulate_new_permit_impact",
                "description": (
                    "Pre-screen a proposed new multi-apartment residential construction permit in a "
                    "Yerevan district: computes SNiP 2.04.02-84 continuous & peak-hour water demand, "
                    "cumulative post-permit district demand, primary Veolia drinking-water source, "
                    "and regulatory stress advisory (high/elevated/moderate)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "district": {
                            "type": "string",
                            "description": "Yerevan district name (EN or HY) or feature_id, e.g. 'Shengavit', 'Ajapnyak', 'Nor Nork'.",
                        },
                        "apartments": {
                            "type": "integer",
                            "description": "Proposed number of apartments (positive integer).",
                        },
                        "planned_residents": {
                            "type": "integer",
                            "description": "Optional planned resident population (if known directly instead of apartments).",
                        },
                        "commercial_factor": {
                            "type": "number",
                            "description": "Optional multiplier 1.0-2.0 for ground-floor commercial/pool amenities.",
                        },
                    },
                    "required": ["district"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_answer",
                "description": (
                    "Deliver a final-response draft after gathering evidence. The backend "
                    "accepts a fully grounded draft; if it returns validation errors, "
                    "correct them and submit again. Do not call it before you have evidence."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "answer_status": {
                            "type": "string",
                            "enum": ["answered", "partial", "unavailable"],
                            "description": (
                                "answered when the request is supported, partial when only "
                                "part is supported, unavailable when the required data is absent."
                            ),
                        },
                        "answer": {
                            "type": "string",
                            "description": (
                                "Concise answer in plain prose. State numbers with units. "
                                "Call observation values modelled or reanalysis, never measured."
                            ),
                        },
                        "claims": {
                            "type": "array",
                            "description": (
                                "One entry for every numeric statement in the answer. Copy the "
                                "complete tuple unchanged from a tool result's claimable_facts, "
                                "then add a short statement expressing that one fact."
                            ),
                            "items": {
                                "type": "object",
                                "properties": {
                                    "fact_id": {"type": "string"},
                                    "operation_id": {"type": "string"},
                                    "statement": {"type": "string"},
                                    "entity_id": {"type": "string"},
                                    "metric": {"type": "string"},
                                    "statistic": {"type": "string"},
                                    "value": {"type": "number"},
                                    "unit": {"type": "string"},
                                    "date": {"type": "string"},
                                    "period_start": {"type": "string"},
                                    "period_end": {"type": "string"},
                                    "source_ids": {
                                        "type": "array",
                                        "items": {"type": "string", "enum": source_ids},
                                    },
                                },
                                "required": [
                                    "fact_id", "operation_id", "statement", "entity_id",
                                    "metric", "statistic", "value", "unit", "date",
                                    "period_start", "period_end", "source_ids",
                                ],
                            },
                        },
                        "data_gaps": {
                            "type": "array",
                            "description": (
                                "Requested information the current data cannot supply. Empty only "
                                "when the question is fully answerable."
                            ),
                            "items": {
                                "type": "object",
                                "properties": {
                                    "requested_data": {"type": "string"},
                                    "reason": {"type": "string"},
                                },
                                "required": ["requested_data", "reason"],
                            },
                        },
                        "evidence": {
                            "type": "array",
                            "description": "Specific findings that support the answer.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "statement": {"type": "string"},
                                    "feature_ids": {"type": "array", "items": {"type": "string"}},
                                    "source_ids": {"type": "array", "items": {"type": "string"}},
                                },
                                "required": ["statement", "source_ids"],
                            },
                        },
                        "limitations": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "What is missing, uncertain or cannot be concluded. "
                                "Required — if you believe there are none, say why."
                            ),
                        },
                        "analysis_and_hypotheses": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "Optional clearly separated investigative hypotheses, likely "
                                "water-waste drivers, cutoff-risk explanations, and recommended "
                                "field/data checks grounded in the retrieved relations and facts. "
                                "Never present a hypothesis as an official measurement."
                            ),
                        },
                        "map_actions": {
                            "type": "array",
                            "description": "How the map should change to show this result.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "action": {
                                        "type": "string",
                                        "enum": [
                                            "highlight_features",
                                            "fit_bounds",
                                            "set_layer_visibility",
                                            "add_result_layer",
                                            "open_feature",
                                            "open_chart",
                                        ],
                                    },
                                    "feature_ids": {"type": "array", "items": {"type": "string"}},
                                    "layer": {"type": "string", "enum": LAYER_ENUM},
                                    "visible": {"type": "boolean"},
                                    "name": {"type": "string", "description": "Label for a result layer."},
                                    "metric": {"type": "string", "enum": metric_keys},
                                    "label": {"type": "string", "description": "Short caption shown in the UI."},
                                },
                                "required": ["action"],
                            },
                        },
                    },
                    "required": [
                        "answer_status", "answer", "claims", "data_gaps", "limitations"
                    ],
                },
            },
        },
    ]


def list_available_data(store: DataStore) -> dict[str, Any]:
    return {
        "operation": "list_available_data",
        "layers": {
            layer: {
                "feature_count": len(features),
                "example_names": [f.name for f in features[:5]],
            }
            for layer, features in store.by_layer.items()
        },
        # Per-metric coverage, so the agent can see which metrics actually carry
        # data before planning around one that does not.
        "metrics": [
            {
                **m.model_dump(mode="json"),
                "observation_count": int((store.observations["metric"] == m.key).sum())
                if not store.observations.empty else 0,
                "features_with_data": int(
                    store.observations.loc[
                        store.observations["metric"] == m.key, "feature_id"
                    ].nunique()
                ) if not store.observations.empty else 0,
            }
            for m in store.metrics.values()
        ],
        "observation_time_range": store.observation_time_range(),
        "observation_count": int(len(store.observations)),
        "permits": {
            "row_count": len(store.permits),
            "scope": "abstraction-location text identifies Yerevan",
            "location_precision": "text_only",
            "candidate_holder_locations": len(store.by_layer.get("permit_locations", [])),
        },
        "features_with_observations": int(store.observations["feature_id"].nunique())
        if not store.observations.empty
        else 0,
        "sources": [s.model_dump(mode="json") for s in store.sources.values()],
        "notes": [
            "Source status identifies publisher/provenance, not measurement method. "
            "Official records include measurements, ordinal status classes, planning "
            "geometry, national statistics and permits; these are not interchangeable. "
            "Secondary sources include both measured GHCN weather observations and "
            "modelled ERA5/GloFAS/CHIRPS series. Inspect the source and metric before "
            "using words such as measured, modelled, official or licensed.",
            "The 'stations' layer is NOT a gauge network. Its positions are derived: "
            "real settlements placed on real rivers, carrying ERA5-Land model estimates "
            "for that position. Call them climate reference points, never gauges or "
            "monitoring stations.",
            "The 'gauges' layer contains measured meteorological observations, not "
            "river-flow or water-level gauges. Many stations are inactive and the "
            "available metrics have different end dates.",
            "Lake Sevan water quality is available only as ordinal classes (1 best, "
            "5 worst) for January 2022 through February 2023; it contains no chemical "
            "concentrations and cannot answer water-quality questions elsewhere.",
            "Groundwater layers are static hydrogeology and Yerevan planning depth "
            "bands, not a monitoring series; no current groundwater level, volume or "
            "trend is available.",
            "Nothing in this dataset is simulated or synthetic.",
            "The permit register gives licensed quantities, not actual abstraction, "
            "consumption or monitored industrial discharge.",
            "The permit_locations layer contains candidate company/facility matches "
            "for only a subset of holders. These are not verified wells, intakes or "
            "discharge outlets, and unmatched holders are withheld.",
        ],
    }


def _resolve_region_arg(
    value: str | None,
    store: DataStore,
    current: ResolvedRegion,
) -> tuple[dict[str, Any], str]:
    """Turn a region argument into real geometry. Never trusts model geometry."""
    if not value or value == "current":
        return current.geometry, current.label
    geom = store.geometry(value)
    if geom is None:
        # Unknown id: fall back to the current region rather than inventing one.
        return current.geometry, f"{current.label} (unknown feature id '{value}' ignored)"
    feature = store.feature(value)
    return mapping(geom), feature.name if feature else value


def dispatch(
    name: str,
    arguments: dict[str, Any],
    store: DataStore,
    region: ResolvedRegion,
    visible_layers: list[str],
) -> dict[str, Any]:
    """Run one tool call and return a JSON-serialisable result."""
    default_layers = visible_layers or LAYER_ENUM

    if name == "list_available_data":
        return list_available_data(store)

    if name == "features_in_region":
        geometry, label = _resolve_region_arg(arguments.get("region"), store, region)
        result = spatial.features_in_region(
            store,
            geometry,
            layers=arguments.get("layers") or default_layers,
            limit=int(arguments.get("limit", 200)),
        )
        result["region_label"] = label
        return result

    if name == "count_features_by_category":
        geometry, label = _resolve_region_arg(arguments.get("region"), store, region)
        result = spatial.count_features_by_category(
            store,
            geometry,
            layers=arguments.get("layers") or default_layers,
            group_by=arguments.get("group_by") or "subtype",
        )
        result["region_label"] = label
        return result

    if name == "nearby_features":
        geometry, label = _resolve_region_arg(arguments.get("region"), store, region)
        result = spatial.nearby_features(
            store,
            target_layers=arguments.get("target_layers") or ["reservoirs"],
            radius_m=float(arguments.get("radius_m", 10000)),
            near_feature_ids=arguments.get("near_feature_ids"),
            near_layers=arguments.get("near_layers") or ["stations"],
            region=geometry,
            limit=int(arguments.get("limit", 200)),
        )
        result["region_label"] = label
        return result

    if name == "trace_network":
        return network.trace_network(
            store,
            feature_id=arguments.get("feature_id", ""),
            direction=arguments.get("direction", "upstream"),
            max_reaches=int(arguments.get("max_reaches", 150)),
            include_layers=arguments.get("include_layers"),
        )

    if name == "feature_details":
        return spatial.feature_details(store, arguments.get("feature_ids") or [])

    if name == "search_permits":
        return permits.search_permits(
            store,
            holder_query=arguments.get("holder_query"),
            purpose_query=arguments.get("purpose_query"),
            resource_type_query=arguments.get("resource_type_query"),
            active_on=arguments.get("active_on"),
            limit=int(arguments.get("limit", 50)),
        )

    if name == "summarize_permits":
        return permits.summarize_permits(
            store,
            group_by=arguments.get("group_by", "purpose"),
            holder_query=arguments.get("holder_query"),
            purpose_query=arguments.get("purpose_query"),
            resource_type_query=arguments.get("resource_type_query"),
            active_on=arguments.get("active_on"),
        )

    if name == "aggregate_timeseries":
        return timeseries.aggregate_timeseries(
            store,
            feature_ids=arguments.get("feature_ids") or [],
            metric=arguments.get("metric", "discharge_m3s"),
            start=arguments.get("start"),
            end=arguments.get("end"),
            rank_by=arguments.get("rank_by", "mean"),
            rank_descending=bool(arguments.get("rank_descending", True)),
        )

    if name == "compare_metrics":
        return timeseries.compare_metrics(
            store,
            left_feature_id=arguments.get("left_feature_id", ""),
            left_metric=arguments.get("left_metric", ""),
            right_feature_id=arguments.get("right_feature_id", ""),
            right_metric=arguments.get("right_metric", ""),
            left_date=arguments.get("left_date"),
            right_date=arguments.get("right_date"),
            tolerance_days=int(arguments.get("tolerance_days", 31)),
        )

    if name == "compare_periods":
        return timeseries.compare_periods(
            store,
            feature_ids=arguments.get("feature_ids") or [],
            metric=arguments.get("metric", "discharge_m3s"),
            period_days=int(arguments.get("period_days", 30)),
        )

    if name == "compare_regions":
        geom_a, label_a = _resolve_region_arg(arguments.get("region_a"), store, region)
        geom_b, label_b = _resolve_region_arg(arguments.get("region_b"), store, region)
        return timeseries.compare_regions(
            store,
            region_a=geom_a,
            region_b=geom_b,
            metric=arguments.get("metric", "discharge_m3s"),
            layers=arguments.get("layers") or ["stations"],
            start=arguments.get("start"),
            end=arguments.get("end"),
            label_a=label_a,
            label_b=label_b,
        )

    if name == "trace_entity_relations":
        return relations.trace_entity_relations(
            store,
            entity_id=arguments.get("entity_id", ""),
            direction=arguments.get("direction", "both"),
            relation_types=arguments.get("relation_types"),
            max_depth=int(arguments.get("max_depth", 3)),
            official_only=bool(arguments.get("official_only", False)),
        )

    if name == "analyze_residential_water_pressure":
        return urban_water.analyze_residential_water_pressure(
            store,
            district_query=arguments.get("district_query"),
            min_year=int(arguments.get("min_year", 2020)),
            max_year=int(arguments.get("max_year", 2026)),
            cutoff_risk=arguments.get("cutoff_risk"),
        )

    if name == "analyze_water_losses_and_stress":
        return urban_water.analyze_water_losses_and_stress(
            store,
            year=int(arguments.get("year", 2023)),
        )

    if name == "simulate_new_permit_impact":
        return governance.simulate_new_permit_impact(
            store,
            district=str(arguments.get("district") or ""),
            apartments=int(arguments["apartments"]) if arguments.get("apartments") is not None else None,
            planned_residents=int(arguments["planned_residents"]) if arguments.get("planned_residents") is not None else None,
            commercial_factor=float(arguments.get("commercial_factor", 1.0)),
        )

    return {"error": f"Unknown tool '{name}'."}


# Short human-readable trace lines. No chain-of-thought is ever exposed.
TRACE_FORMATTERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], str]] = {
    "list_available_data": lambda a, r: "Checked the data inventory",
    "features_in_region": lambda a, r: f"Queried {r.get('count', 0)} features in {r.get('region_label', 'the region')}",
    "count_features_by_category": lambda a, r: (
        f"Counted {r.get('total', 0)} features in {r.get('region_label', 'the region')} "
        f"across {len(r.get('groups') or [])} {r.get('grouped_by', 'category')} groups (exhaustive)"
    ),
    "nearby_features": lambda a, r: (
        f"Tested {r.get('reference_count', 0)} reference features for proximity within "
        f"{int(r.get('radius_m', 0)) // 1000} km, found {r.get('count', 0)}"
    ),
    "feature_details": lambda a, r: f"Read details for {r.get('count', 0)} features",
    "search_permits": lambda a, r: (
        f"Searched Yerevan permit records and found {r.get('count', 0)} matching rows"
    ),
    "summarize_permits": lambda a, r: (
        f"Summarized {r.get('permit_row_count', 0)} Yerevan permit rows by "
        f"{r.get('group_by', 'purpose')}"
    ),
    "trace_network": lambda a, r: (
        f"Traced {r.get('direction', 'upstream')} through {r.get('count', 0)} river reaches "
        f"({r.get('total_length_km', 0):.0f} km) and found "
        f"{len(r.get('connected_features') or [])} connected features"
    ),
    "aggregate_timeseries": lambda a, r: (
        f"Aggregated {a.get('metric', 'a metric')} for {r.get('count', 0)} features "
        f"({r.get('features_without_data', 0)} without data)"
    ),
    "compare_periods": lambda a, r: (
        f"Compared two {a.get('period_days', 30)}-day periods of {r.get('metric', 'a metric')} "
        f"across {r.get('count', 0)} features: {r.get('n_declines', 0)} declines, "
        f"{r.get('n_increases', 0)} increases, {r.get('n_not_comparable', 0)} not comparable"
    ),
    "compare_regions": lambda a, r: f"Compared {a.get('metric', 'a metric')} between two regions",
    "compare_metrics": lambda a, r: (
        f"Computed {a.get('left_metric', 'a value')} minus {a.get('right_metric', 'a value')}: "
        + (f"{r.get('difference')} {r.get('unit', '')}".strip()
           if r.get("comparable") else "not comparable")
    ),
    "trace_entity_relations": lambda a, r: (
        f"Traversed {r.get('edge_count', 0)} typed relations ({r.get('direction', 'both')}) "
        f"connecting {r.get('connected_entity_count', 0)} entities"
    ),
    "analyze_residential_water_pressure": lambda a, r: (
        f"Analyzed {(r.get('summary') or {}).get('development_count', 0)} residential "
        f"developments ({(r.get('summary') or {}).get('total_water_demand_norm_mcm_year', 0)} mln m3/yr norm est)"
    ),
    "analyze_water_losses_and_stress": lambda a, r: (
        f"Analyzed official {r.get('year', 2023)} Armstat transit losses across "
        f"{len(r.get('marzes') or [])} marzes and {len(r.get('yerevan_districts') or [])} Yerevan districts"
    ),
    "simulate_new_permit_impact": lambda a, r: (
        f"Pre-screened proposed permit in {(r.get('district') or {}).get('name_en', a.get('district', ''))}: "
        f"{(r.get('proposed_project') or {}).get('water_demand_norm_m3_year', 0)} m3/yr norm "
        f"({(r.get('advisory') or {}).get('level', 'reviewed')})"
    ),
}


def format_trace(name: str, arguments: dict[str, Any], result: dict[str, Any]) -> str:
    formatter = TRACE_FORMATTERS.get(name)
    if formatter is None:
        return f"Ran {name}"
    try:
        return formatter(arguments, result)
    except Exception:  # noqa: BLE001 - a trace line must never break a response
        return f"Ran {name}"
