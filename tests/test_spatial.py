"""Polygon intersection, distance queries and feature details."""
from __future__ import annotations

import pytest

from openwater.datastore import DataStore
from openwater.tools import spatial


def test_region_selects_only_intersecting_features(store: DataStore, region_covering_stations: dict):
    result = spatial.features_in_region(store, region_covering_stations)
    found = {f["id"] for f in result["features"]}

    assert "station:a" in found
    assert "station:b" in found
    assert "river:test" in found
    assert "reservoir:near" in found
    # Outside the box in both axes.
    assert "reservoir:far" not in found
    # North of the box.
    assert "lake:test" not in found


def test_layer_filter_restricts_results(store: DataStore, region_covering_stations: dict):
    result = spatial.features_in_region(store, region_covering_stations, layers=["stations"])
    assert {f["layer"] for f in result["features"]} == {"stations"}


def test_line_length_is_clipped_to_the_region(store: DataStore):
    """A river crossing the region reports only the part inside it."""
    # The river runs 43.9 -> 44.3; this box covers 44.0 -> 44.1 of it.
    box = {
        "type": "Polygon",
        "coordinates": [[[44.0, 39.9], [44.1, 39.9], [44.1, 40.1], [44.0, 40.1], [44.0, 39.9]]],
    }
    result = spatial.features_in_region(store, box, layers=["rivers"])
    river = next(f for f in result["features"] if f["id"] == "river:test")

    # 0.1 degrees of longitude at latitude 40 is roughly 8.5 km.
    assert river["length_km_in_region"] == pytest.approx(8.5, abs=0.3)
    assert river["fully_inside"] is False


def test_every_result_carries_source_ids(store: DataStore, region_covering_stations: dict):
    result = spatial.features_in_region(store, region_covering_stations)
    assert result["source_ids"]
    assert all("source_id" in f for f in result["features"])


def test_truncation_is_reported_not_silent(store: DataStore, region_covering_stations: dict):
    result = spatial.features_in_region(store, region_covering_stations, limit=1)
    assert result["truncated"] is True
    assert result["count"] == 1
    assert any("truncat" in note.lower() for note in result["notes"])


def test_distance_query_respects_the_radius(store: DataStore):
    """Station A and B are ~8.5 km apart, so the radius decides the outcome."""
    near = spatial.nearby_features(
        store, target_layers=["stations"], radius_m=10_000, near_feature_ids=["station:a"]
    )
    assert "station:b" in {m["id"] for m in near["matches"]}

    far = spatial.nearby_features(
        store, target_layers=["stations"], radius_m=5_000, near_feature_ids=["station:a"]
    )
    assert "station:b" not in {m["id"] for m in far["matches"]}


def test_distance_is_measured_in_metres(store: DataStore):
    result = spatial.nearby_features(
        store, target_layers=["stations"], radius_m=20_000, near_feature_ids=["station:a"]
    )
    match = next(m for m in result["matches"] if m["id"] == "station:b")
    assert match["distance_m"] == pytest.approx(8500, abs=300)


def test_proximity_result_refuses_to_imply_causation(store: DataStore):
    result = spatial.nearby_features(
        store, target_layers=["reservoirs"], radius_m=10_000, near_layers=["stations"]
    )
    joined = " ".join(result["notes"]).lower()
    assert "causation" in joined
    assert "straight-line" in joined


def test_nearby_reports_the_reference_it_matched(store: DataStore):
    result = spatial.nearby_features(
        store, target_layers=["reservoirs"], radius_m=10_000, near_layers=["stations"]
    )
    match = next(m for m in result["matches"] if m["id"] == "reservoir:near")
    assert match["nearest_feature_id"] == "station:a"
    assert match["nearest_feature_source_id"] == "src-test-derived"


def test_no_reference_features_yields_no_matches_not_an_error(store: DataStore):
    result = spatial.nearby_features(
        store, target_layers=["reservoirs"], radius_m=10_000, near_feature_ids=["station:missing"]
    )
    assert result["count"] == 0
    assert result["notes"]


def test_feature_details_reports_unknown_ids(store: DataStore):
    result = spatial.feature_details(store, ["station:a", "station:does-not-exist"])
    assert result["count"] == 1
    assert result["missing_ids"] == ["station:does-not-exist"]
    assert any("not available" in note.lower() for note in result["notes"])


def test_feature_details_includes_source_metadata(store: DataStore):
    result = spatial.feature_details(store, ["station:a"])
    assert "src-test-derived" in result["sources"]
    assert result["sources"]["src-test-derived"]["status"] == "derived"


def test_real_seed_data_loads_and_is_queryable(seed_store: DataStore):
    """The committed snapshot must actually work, not just the fixtures."""
    assert seed_store.stats()["features"] > 100
    assert seed_store.by_layer["stations"]
    assert seed_store.by_layer["rivers"]

    # A box over the Ararat valley must contain something.
    box = {
        "type": "Polygon",
        "coordinates": [[[44.0, 40.0], [44.8, 40.0], [44.8, 40.4], [44.0, 40.4], [44.0, 40.0]]],
    }
    result = spatial.features_in_region(seed_store, box)
    assert result["count"] > 0
    assert result["source_ids"]
