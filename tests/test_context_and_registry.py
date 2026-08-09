"""Region priority, tool dispatch and the provenance guarantees on results."""
from __future__ import annotations

from openwater.context import MapContext, Viewport, resolve_region
from openwater.datastore import DataStore
from openwater.tools import registry

REGION = {
    "type": "Polygon",
    "coordinates": [[[43.95, 39.95], [44.15, 39.95], [44.15, 40.10],
                     [43.95, 40.10], [43.95, 39.95]]],
}


def test_drawn_region_wins(store: DataStore):
    context = MapContext(
        region=REGION,
        selected_feature_ids=["station:a"],
        viewport=Viewport(west=43, south=39, east=45, north=41),
    )
    assert resolve_region(context, store).origin == "drawn"


def test_selected_feature_beats_viewport(store: DataStore):
    context = MapContext(
        selected_feature_ids=["lake:test"],
        viewport=Viewport(west=43, south=39, east=45, north=41),
    )
    resolved = resolve_region(context, store)
    assert resolved.origin == "selected_feature"
    assert "Test Lake" in resolved.label


def test_viewport_beats_the_country_fallback(store: DataStore):
    context = MapContext(viewport=Viewport(west=43, south=39, east=45, north=41))
    assert resolve_region(context, store).origin == "viewport"


def test_country_is_the_last_resort(store: DataStore):
    resolved = resolve_region(MapContext(), store)
    assert resolved.origin == "country"
    assert "Armenia" in resolved.label


def test_unknown_selected_feature_falls_through(store: DataStore):
    context = MapContext(
        selected_feature_ids=["station:does-not-exist"],
        viewport=Viewport(west=43, south=39, east=45, north=41),
    )
    assert resolve_region(context, store).origin == "viewport"


# -- dispatch ---------------------------------------------------------------
def _region(store: DataStore):
    return resolve_region(MapContext(region=REGION), store)


def test_dispatch_injects_the_current_region(store: DataStore):
    result = registry.dispatch("features_in_region", {}, store, _region(store), ["stations"])
    assert result["count"] > 0
    assert {f["layer"] for f in result["features"]} == {"stations"}


def test_dispatch_defaults_to_visible_layers(store: DataStore):
    result = registry.dispatch("features_in_region", {}, store, _region(store), ["rivers"])
    assert {f["layer"] for f in result["features"]} == {"rivers"}


def test_model_supplied_region_id_resolves_to_real_geometry(store: DataStore):
    result = registry.dispatch(
        "features_in_region", {"region": "admin:test:region"}, store, _region(store), []
    )
    assert "Test Marz" in result["region_label"]


def test_unknown_region_id_falls_back_rather_than_failing(store: DataStore):
    result = registry.dispatch(
        "features_in_region", {"region": "admin:invented"}, store, _region(store), ["stations"]
    )
    assert "unknown feature id" in result["region_label"]
    assert result["count"] > 0


def test_unknown_tool_returns_an_error(store: DataStore):
    result = registry.dispatch("drop_tables", {}, store, _region(store), [])
    assert "error" in result


def test_every_tool_result_exposes_source_ids(store: DataStore):
    region = _region(store)
    calls = [
        ("features_in_region", {}),
        ("count_features_by_category", {"layers": ["stations"], "group_by": "kind"}),
        ("nearby_features", {"target_layers": ["reservoirs"], "radius_m": 10000}),
        ("feature_details", {"feature_ids": ["station:a"]}),
        ("aggregate_timeseries", {"feature_ids": ["station:a"], "metric": "discharge_m3s"}),
        ("compare_periods", {"feature_ids": ["station:a"], "metric": "discharge_m3s"}),
        ("search_permits", {"holder_query": "Alpha"}),
        ("summarize_permits", {"group_by": "purpose"}),
    ]
    for name, arguments in calls:
        result = registry.dispatch(name, arguments, store, region, ["stations", "reservoirs"])
        assert "source_ids" in result, f"{name} did not report source_ids"


def test_inventory_declares_what_is_absent(store: DataStore):
    result = registry.list_available_data(store)
    joined = " ".join(result["notes"]).lower()
    assert "simulated" in joined
    assert "derived" in joined
    # The inventory must be explicit about categories the dataset does not cover.
    assert "licensed" in joined
    assert "quality" in joined
    assert "secondary sources include both measured" in joined
    assert "no water quality" not in joined


def test_permit_tools_are_advertised(store: DataStore):
    names = {spec["function"]["name"] for spec in registry.tool_specs(store)}
    assert {"search_permits", "summarize_permits"} <= names
    assert registry.list_available_data(store)["permits"]["row_count"] == 3


def test_tool_specs_only_advertise_real_metrics(store: DataStore):
    specs = registry.tool_specs(store)
    aggregate = next(s for s in specs if s["function"]["name"] == "aggregate_timeseries")
    metrics = aggregate["function"]["parameters"]["properties"]["metric"]["enum"]
    assert set(metrics) == set(store.metrics)


def test_submit_answer_requires_limitations(store: DataStore):
    specs = registry.tool_specs(store)
    submit = next(s for s in specs if s["function"]["name"] == "submit_answer")
    required = set(submit["function"]["parameters"]["required"])
    assert {"answer_status", "answer", "claims", "data_gaps", "limitations"} <= required


def test_submit_answer_claim_contract_is_machine_readable(store: DataStore):
    specs = registry.tool_specs(store)
    submit = next(s for s in specs if s["function"]["name"] == "submit_answer")
    claim = submit["function"]["parameters"]["properties"]["claims"]["items"]
    required = set(claim["required"])

    assert {"fact_id", "operation_id", "entity_id", "metric", "statistic",
            "value", "unit", "date", "source_ids", "statement"} <= required


def test_trace_lines_never_raise(store: DataStore):
    line = registry.format_trace("compare_periods", {}, {})
    assert isinstance(line, str) and line
