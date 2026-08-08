"""Map actions must be validated, not trusted."""
from __future__ import annotations

from openwater.datastore import DataStore
from openwater.mapactions import validate_actions


def test_unknown_feature_ids_are_dropped_with_a_warning(store: DataStore):
    actions, warnings = validate_actions(
        [{"action": "highlight_features", "feature_ids": ["station:a", "station:invented"]}],
        store,
    )
    assert actions[0]["feature_ids"] == ["station:a"]
    assert any("station:invented" in w for w in warnings)


def test_action_referencing_only_unknown_features_is_dropped(store: DataStore):
    actions, warnings = validate_actions(
        [{"action": "highlight_features", "feature_ids": ["nope:1", "nope:2"]}], store
    )
    assert actions == []
    assert warnings


def test_unsupported_action_is_rejected(store: DataStore):
    actions, warnings = validate_actions(
        [{"action": "execute_sql", "feature_ids": ["station:a"]}], store
    )
    assert actions == []
    assert any("execute_sql" in w for w in warnings)


def test_fit_bounds_computes_a_real_bbox(store: DataStore):
    actions, _ = validate_actions(
        [{"action": "fit_bounds", "feature_ids": ["station:a", "station:b"]}], store
    )
    west, south, east, north = actions[0]["bbox"]
    assert west < east and south <= north
    assert 43.9 < west < 44.05
    assert 44.05 < east < 44.15


def test_fit_bounds_falls_back_to_the_region(store: DataStore):
    """The model often asks to zoom to the region without naming features."""
    actions, warnings = validate_actions(
        [{"action": "fit_bounds", "feature_ids": []}], store, region_bbox=[43.0, 39.0, 45.0, 41.0]
    )
    assert actions[0]["bbox"] == [43.0, 39.0, 45.0, 41.0]
    assert not warnings


def test_result_layer_geometry_comes_from_the_datastore(store: DataStore):
    """A model cannot draw shapes; it can only name features that exist."""
    actions, _ = validate_actions(
        [{"action": "add_result_layer", "name": "Declines", "feature_ids": ["station:a"],
          "geojson": {"type": "FeatureCollection", "features": [{"fabricated": True}]}}],
        store,
    )
    collection = actions[0]["geojson"]
    assert len(collection["features"]) == 1
    assert collection["features"][0]["properties"]["id"] == "station:a"
    assert collection["features"][0]["geometry"]["type"] == "Point"


def test_layer_visibility_rejects_unknown_layers(store: DataStore):
    actions, warnings = validate_actions(
        [{"action": "set_layer_visibility", "layer": "pipelines", "visible": True}], store
    )
    assert actions == []
    assert warnings

    actions, _ = validate_actions(
        [{"action": "set_layer_visibility", "layer": "stations", "visible": False}], store
    )
    assert actions[0] == {"action": "set_layer_visibility", "layer": "stations", "visible": False}


def test_open_chart_rejects_an_unknown_metric(store: DataStore):
    actions, warnings = validate_actions(
        [{"action": "open_chart", "feature_ids": ["station:a"], "metric": "nitrate_mg_l"}], store
    )
    assert actions == []
    assert any("nitrate_mg_l" in w for w in warnings)


def test_action_count_is_capped(store: DataStore):
    raw = [{"action": "highlight_features", "feature_ids": ["station:a"]} for _ in range(50)]
    actions, _ = validate_actions(raw, store)
    assert len(actions) <= 8


def test_malformed_input_does_not_raise(store: DataStore):
    actions, _ = validate_actions(
        ["not a dict", {"action": None}, {}, {"action": "highlight_features"}], store  # type: ignore[list-item]
    )
    assert isinstance(actions, list)
