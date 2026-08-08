"""River-network connectivity.

The fixture network is:

    reach:head-a (10 km2) ─┐
                           ├─> reach:mid (60) ─> reach:outlet (200)
    reach:head-b (15 km2) ─┘

    reach:isolated (30 km2)   — a separate system
"""
from __future__ import annotations

from openwater.datastore import DataStore
from openwater.tools import network


def test_topology_is_indexed_both_ways(store: DataStore):
    assert store.next_down["reach:head-a"] == "reach:mid"
    assert store.next_down["reach:mid"] == "reach:outlet"
    assert "reach:outlet" not in store.next_down  # network outlet
    assert set(store.upstream_of["reach:mid"]) == {"reach:head-a", "reach:head-b"}


def test_downstream_walk_reaches_the_outlet(store: DataStore):
    result = network.trace_network(store, "reach:head-a", "downstream")
    ids = [r["id"] for r in result["reaches"]]
    assert ids == ["reach:head-a", "reach:mid", "reach:outlet"]


def test_upstream_walk_collects_both_tributaries(store: DataStore):
    result = network.trace_network(store, "reach:outlet", "upstream")
    ids = {r["id"] for r in result["reaches"]}
    assert ids == {"reach:outlet", "reach:mid", "reach:head-a", "reach:head-b"}


def test_trace_never_crosses_into_a_different_system(store: DataStore):
    """The whole point of connectivity: an unconnected reach must not appear."""
    for direction in ("upstream", "downstream"):
        result = network.trace_network(store, "reach:head-a", direction)
        assert "reach:isolated" not in {r["id"] for r in result["reaches"]}


def test_discharge_grows_downstream(store: DataStore):
    result = network.trace_network(store, "reach:head-a", "downstream")
    discharges = [r["discharge_avg_m3s"] for r in result["reaches"]]
    assert discharges == sorted(discharges)


def test_start_catchment_is_reported(store: DataStore):
    result = network.trace_network(store, "reach:outlet", "upstream")
    assert result["start_catchment_km2"] == 200.0


def test_point_feature_snaps_onto_the_network(store: DataStore):
    result = network.trace_network(store, "station:a", "downstream")
    assert result["count"] > 0
    assert result["start_reach_ids"]


def test_polygon_seeds_from_every_reach_it_touches(store: DataStore):
    """A lake is entered by many reaches; seeding from one understates it."""
    # The test lake sits away from the network, so use the admin polygon, which
    # covers the whole fixture network.
    result = network.trace_network(store, "admin:test:region", "upstream")
    assert len(result["start_reach_ids"]) > 1
    assert result["count"] >= 4


def test_unknown_feature_explains_itself(store: DataStore):
    result = network.trace_network(store, "station:nonexistent", "upstream")
    assert result["count"] == 0
    assert result["notes"]
    assert "Unknown feature" in result["notes"][0]


def test_result_distinguishes_connectivity_from_proximity(store: DataStore):
    result = network.trace_network(store, "reach:head-a", "downstream")
    joined = " ".join(result["notes"]).lower()
    assert "distance search" in joined or "proximity" in joined


def test_downstream_result_refuses_to_imply_causation(store: DataStore):
    result = network.trace_network(store, "reach:head-a", "downstream")
    joined = " ".join(result["notes"]).lower()
    assert "does not" in joined


def test_walk_is_capped_and_says_so(store: DataStore):
    result = network.trace_network(store, "reach:outlet", "upstream", max_reaches=2)
    assert result["count"] <= 2
    assert result["truncated"] is True
    assert any("limit" in note.lower() for note in result["notes"])


def test_connected_features_are_reported_with_sources(store: DataStore):
    result = network.trace_network(
        store, "reach:head-a", "downstream", include_layers=["stations"]
    )
    for feature in result["connected_features"]:
        assert feature["source_id"]
    assert result["source_ids"]


def test_lake_outlet_is_excluded_from_its_own_upstream_trace(seed_store: DataStore):
    """Regression: the Hrazdan flows OUT of Sevan but appeared in its inflows.

    A polygon is touched by both its inflows and its outlet; seeding from all
    of them put the outlet in the lake's own "what drains into me" answer.
    """
    if not seed_store.by_layer.get("reaches"):
        pytest.skip("reaches layer not built in this checkout")

    sevan = next(f for f in seed_store.by_layer["lakes"] if "Sevan" in f.name)
    hrazdan = next(f for f in seed_store.by_layer["rivers"] if f.name == "Hrazdan")
    corridor = seed_store.metric_geometry(hrazdan.id).buffer(300)

    def on_hrazdan(result: dict) -> int:
        return sum(
            1 for reach in result["reaches"]
            if (geom := seed_store.metric_geometry(reach["id"])) is not None
            and corridor.contains(geom)
        )

    upstream = network.trace_network(seed_store, sevan.id, "upstream", max_reaches=600)
    assert on_hrazdan(upstream) == 0, "the outlet is still in the upstream trace"

    downstream = network.trace_network(seed_store, sevan.id, "downstream", max_reaches=600)
    assert on_hrazdan(downstream) > 0, "the outlet should be downstream of the lake"
    assert len(downstream["start_reach_ids"]) < len(upstream["start_reach_ids"])


def test_catchment_survives_outlet_exclusion(seed_store: DataStore):
    """The outlet holds the total drained area, so excluding it from the walk
    must not also drop it from the catchment figure."""
    if not seed_store.by_layer.get("reaches"):
        pytest.skip("reaches layer not built in this checkout")
    sevan = next(f for f in seed_store.by_layer["lakes"] if "Sevan" in f.name)

    upstream = network.trace_network(seed_store, sevan.id, "upstream", max_reaches=600)
    downstream = network.trace_network(seed_store, sevan.id, "downstream", max_reaches=600)

    # Published Sevan catchment is about 4,900 km2.
    assert 4500 <= upstream["start_catchment_km2"] <= 5200
    # Both directions describe the same basin, so both report the same area.
    assert upstream["start_catchment_km2"] == downstream["start_catchment_km2"]


def test_real_network_traces_lake_sevan_basin(seed_store: DataStore):
    """Against the committed data: Sevan's basin is a published ~4,900 km2."""
    if not seed_store.by_layer.get("reaches"):
        return  # reaches layer not built in this checkout
    sevan = next(f for f in seed_store.by_layer["lakes"] if "Sevan" in f.name)
    result = network.trace_network(seed_store, sevan.id, "upstream", max_reaches=600)
    assert result["count"] > 100
    assert 4000 <= result["start_catchment_km2"] <= 5500
