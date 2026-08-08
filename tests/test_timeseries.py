"""Period aggregation, comparison, trend, and missing-data behaviour."""
from __future__ import annotations

import pytest

from openwater.datastore import DataStore
from openwater.tools import timeseries

ALL_STATIONS = ["station:a", "station:b", "station:no-data"]


def test_aggregate_computes_mean_over_the_window(store: DataStore):
    result = timeseries.aggregate_timeseries(
        store, ["station:a"], "discharge_m3s", start="2025-01-01", end="2025-01-31"
    )
    record = result["results"][0]
    assert record["mean"] == pytest.approx(10.0)
    assert record["n_values"] == 3


def test_window_bounds_are_respected(store: DataStore):
    january = timeseries.aggregate_timeseries(
        store, ["station:a"], "discharge_m3s", start="2025-01-01", end="2025-01-31"
    )["results"][0]
    february = timeseries.aggregate_timeseries(
        store, ["station:a"], "discharge_m3s", start="2025-02-01", end="2025-02-28"
    )["results"][0]

    assert january["mean"] == pytest.approx(10.0)
    assert february["mean"] == pytest.approx(5.0)


def test_missing_value_is_never_read_as_zero(store: DataStore):
    """Station B has one blank value; its mean must stay 10, not drop to 8.75."""
    result = timeseries.aggregate_timeseries(
        store, ["station:b"], "discharge_m3s", start="2025-02-01", end="2025-02-28"
    )
    record = result["results"][0]
    assert record["mean"] == pytest.approx(10.0)
    # Four rows exist in the window, but only three carry a value.
    assert record["n_observations"] == 4
    assert record["n_values"] == 3


def test_feature_without_data_is_unavailable_not_zero(store: DataStore):
    result = timeseries.aggregate_timeseries(store, ALL_STATIONS, "discharge_m3s")
    record = next(r for r in result["results"] if r["feature_id"] == "station:no-data")

    assert record["available"] is False
    assert "mean" not in record or record.get("mean") is None
    assert result["features_without_data"] == 1
    assert any("not available" in note.lower() for note in result["notes"])


def test_short_series_returns_its_exact_dated_values(store: DataStore):
    """Without these, a caller has to infer which value goes with which date —
    and gets it wrong, misattributing figures to the wrong year."""
    result = timeseries.aggregate_timeseries(store, ["station:a"], "discharge_m3s")
    record = result["results"][0]

    assert "points" in record
    assert [p["timestamp"] for p in record["points"]] == sorted(
        p["timestamp"] for p in record["points"]
    )
    january = [p for p in record["points"] if p["timestamp"].startswith("2025-01")]
    february = [p for p in record["points"] if p["timestamp"].startswith("2025-02")]
    assert all(p["value"] == pytest.approx(10.0) for p in january)
    assert all(p["value"] == pytest.approx(5.0) for p in february)
    assert any("points" in note for note in result["notes"])


def test_missing_values_are_omitted_from_points_not_zeroed(store: DataStore):
    result = timeseries.aggregate_timeseries(store, ["station:b"], "discharge_m3s")
    points = result["results"][0]["points"]
    assert all(p["value"] is not None for p in points)
    assert all(p["value"] != 0 for p in points)
    # Four rows exist in February but one is blank, so it must not appear.
    assert len(points) == 6


def test_points_are_omitted_for_long_series(store: DataStore):
    """Inlining a multi-year daily series would flood the caller's context."""
    from openwater.tools.timeseries import MAX_POINTS_TO_INLINE

    result = timeseries.aggregate_timeseries(store, ["station:a"], "discharge_m3s")
    record = result["results"][0]
    if record["n_values"] > MAX_POINTS_TO_INLINE:
        assert "points" not in record


def test_points_carry_their_provenance(store: DataStore):
    result = timeseries.aggregate_timeseries(store, ["station:a"], "discharge_m3s")
    assert all(p["status"] for p in result["results"][0]["points"])


def test_trend_slope_is_negative_for_a_falling_series(store: DataStore):
    result = timeseries.aggregate_timeseries(store, ["station:a"], "discharge_m3s")
    trend = result["results"][0]["trend"]
    assert trend["available"] is True
    assert trend["slope_per_day"] < 0


def test_compare_periods_detects_a_known_decline(store: DataStore):
    result = timeseries.compare_periods(
        store, ALL_STATIONS, "discharge_m3s",
        recent_start="2025-02-01", recent_end="2025-02-28",
        previous_start="2025-01-01", previous_end="2025-01-31",
    )
    station_a = next(r for r in result["results"] if r["feature_id"] == "station:a")

    assert station_a["direction"] == "decline"
    assert station_a["change"] == pytest.approx(-5.0)
    assert station_a["change_pct"] == pytest.approx(-50.0)


def test_compare_periods_detects_stability(store: DataStore):
    result = timeseries.compare_periods(
        store, ALL_STATIONS, "discharge_m3s",
        recent_start="2025-02-01", recent_end="2025-02-28",
        previous_start="2025-01-01", previous_end="2025-01-31",
    )
    station_b = next(r for r in result["results"] if r["feature_id"] == "station:b")
    assert station_b["direction"] == "stable"


def test_incomparable_feature_is_not_reported_as_no_change(store: DataStore):
    result = timeseries.compare_periods(
        store, ALL_STATIONS, "discharge_m3s",
        recent_start="2025-02-01", recent_end="2025-02-28",
        previous_start="2025-01-01", previous_end="2025-01-31",
    )
    no_data = next(r for r in result["results"] if r["feature_id"] == "station:no-data")

    assert no_data["direction"] == "not_available"
    assert no_data["change"] is None
    assert no_data["change_pct"] is None
    assert result["n_not_comparable"] == 1
    assert any("not comparable" in note.lower() for note in result["notes"])


def test_declines_are_sorted_first(store: DataStore):
    result = timeseries.compare_periods(
        store, ALL_STATIONS, "discharge_m3s",
        recent_start="2025-02-01", recent_end="2025-02-28",
        previous_start="2025-01-01", previous_end="2025-01-31",
    )
    assert result["results"][0]["feature_id"] == "station:a"
    assert result["results"][-1]["direction"] == "not_available"


def test_simulated_sources_force_a_labelling_note(store: DataStore):
    result = timeseries.compare_periods(
        store, ALL_STATIONS, "discharge_m3s",
        recent_start="2025-02-01", recent_end="2025-02-28",
        previous_start="2025-01-01", previous_end="2025-01-31",
    )
    assert any("simulated" in note.lower() for note in result["notes"])


def test_derived_windows_run_backwards_from_the_latest_observation(store: DataStore):
    result = timeseries.compare_periods(store, ["station:a"], "discharge_m3s", period_days=30)
    # Latest observation is 2025-02-27 (station B's blank row) / 2025-02-25.
    assert result["recent_period"]["end"] >= "2025-02-25"
    assert result["previous_period"]["end"] < result["recent_period"]["start"]


def test_no_observations_at_all_returns_an_explanation(store: DataStore):
    result = timeseries.compare_periods(store, ["station:no-data"], "discharge_m3s")
    assert result["count"] == 0
    assert result["notes"]


def test_compare_regions_excludes_empty_side_from_the_difference(store: DataStore):
    with_data = {
        "type": "Polygon",
        "coordinates": [[[43.95, 39.95], [44.15, 39.95], [44.15, 40.05],
                         [43.95, 40.05], [43.95, 39.95]]],
    }
    empty = {
        "type": "Polygon",
        "coordinates": [[[45.4, 40.9], [45.5, 40.9], [45.5, 41.0], [45.4, 41.0], [45.4, 40.9]]],
    }
    result = timeseries.compare_regions(store, with_data, empty, "discharge_m3s")

    assert result["regions"][0]["available"] is True
    assert result["regions"][1]["available"] is False
    assert result["difference_a_minus_b"] is None
    assert any("no usable data" in note.lower() for note in result["notes"])
