"""compare_metrics — the tool that exists so the model never does arithmetic.

Before this existed, an answer like "Lake Sevan is 1.07 m below its required
level" was produced by DeepSeek subtracting two numbers it had read out of two
separate tool results. That is precisely where wrong numbers come from.
"""
from __future__ import annotations

import pytest

from openwater.datastore import DataStore
from openwater.tools import timeseries


def test_difference_is_computed_deterministically(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
        left_date="2025-06-30", right_date="2025-06-30",
    )
    assert result["comparable"] is True
    assert result["difference"] == pytest.approx(-1.07)
    assert result["unit"] == "m"


def test_both_operands_carry_their_own_provenance(store: DataStore):
    """A difference is only auditable if each side is traceable."""
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
        left_date="2025-06-30", right_date="2025-06-30",
    )
    for side in (result["left"], result["right"]):
        assert side["value"] is not None
        assert side["unit"]
        assert side["matched_date"]
        assert side["source_id"]
        assert side["status"]
    assert result["source_ids"]


def test_mismatched_units_refuse_to_subtract(store: DataStore):
    """Metres minus cubic metres per second is not a number."""
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "discharge_m3s",
    )
    assert result["comparable"] is False
    assert result["difference"] is None
    assert any("unit" in note.lower() for note in result["notes"])


def test_missing_side_yields_null_not_zero(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:no-data", "level_m",
    )
    assert result["comparable"] is False
    assert result["difference"] is None
    assert any("not a difference of zero" in note for note in result["notes"])


def test_unknown_feature_is_reported_not_guessed(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:invented", "level_m",
    )
    assert result["comparable"] is False
    assert "Unknown feature" in result["right"]["reason"]


def test_percentage_is_suppressed_across_different_metrics(store: DataStore):
    """1.07 m on a ~1900 m datum is '0.06%', which would be misleading."""
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
        left_date="2025-06-30", right_date="2025-06-30",
    )
    assert result["percent_difference"] is None
    assert any("different metrics" in note for note in result["notes"])


def test_percentage_is_reported_for_like_with_like(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "level_m",
        left_date="2025-06-30", right_date="2024-06-30",
    )
    assert result["difference"] == pytest.approx(0.22)
    assert result["percent_difference"] is not None


def test_matched_date_is_reported_when_it_differs(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
        left_date="2025-06-25", right_date="2025-06-30", tolerance_days=31,
    )
    assert result["left"]["matched_date"] == "2025-06-30"
    assert result["left"]["requested_date"] == "2025-06-25"
    assert any("nearest value" in note for note in result["notes"])


def test_date_outside_tolerance_is_refused(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
        left_date="2020-01-01", right_date="2025-06-30", tolerance_days=5,
    )
    assert result["comparable"] is False
    assert "tolerance" in result["left"]["reason"]


def test_omitting_dates_uses_the_latest_value(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
    )
    assert result["left"]["matched_date"] == "2025-06-30"


def test_values_from_different_years_are_flagged_not_silently_compared(store: DataStore):
    """Regression: a 2026 lake level was compared against a 2025 legal target.

    The difference looked authoritative and meant nothing.
    """
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "level_m",
        left_date="2025-06-30", right_date="2024-06-30",
    )
    assert result["dates_aligned"] is False
    assert result["date_gap_days"] >= 360
    assert any("not a like-for-like comparison" in note for note in result["notes"])


def test_same_date_comparison_is_marked_aligned(store: DataStore):
    result = timeseries.compare_metrics(
        store, "station:a", "level_m", "station:a", "target_level_m",
        left_date="2025-06-30", right_date="2025-06-30",
    )
    assert result["dates_aligned"] is True
    assert result["date_gap_days"] == 0
    assert not any("like-for-like" in note for note in result["notes"])


def test_real_sevan_gap_matches_published_figures(seed_store: DataStore):
    """End-to-end on committed data: 1900.22 against a required 1901.29."""
    sevan = "lake:lake-sevan:36956"
    if seed_store.observations_for([sevan], "lake_level_m").empty:
        pytest.skip("cadastre snapshot not built in this checkout")

    result = timeseries.compare_metrics(
        seed_store, sevan, "lake_level_m", sevan, "lake_level_required_m",
        left_date="2025-12-31", right_date="2025-12-31",
    )
    assert result["left"]["value"] == pytest.approx(1900.22, abs=0.01)
    assert result["right"]["value"] == pytest.approx(1901.29, abs=0.01)
    assert result["difference"] == pytest.approx(-1.07, abs=0.01)
    assert result["left"]["status"] == "official"


# -- ranking ---------------------------------------------------------------
def test_ranking_orders_by_the_requested_key(store: DataStore):
    result = timeseries.aggregate_timeseries(
        store, ["station:a", "station:b", "station:no-data"], "discharge_m3s"
    )
    ranked = sorted(
        (r for r in result["results"] if r["rank"] is not None), key=lambda r: r["rank"]
    )
    # Station B averages 10, station A averages 7.5 across the whole window.
    assert ranked[0]["feature_id"] == "station:b"
    assert [r["rank"] for r in ranked] == list(range(1, len(ranked) + 1))


def test_features_without_data_are_unranked_not_ranked_last(store: DataStore):
    """Ranking them last would imply they came bottom on the measurement."""
    result = timeseries.aggregate_timeseries(
        store, ["station:a", "station:b", "station:no-data"], "discharge_m3s"
    )
    no_data = next(r for r in result["results"] if r["feature_id"] == "station:no-data")
    assert no_data["rank"] is None


def test_ranking_direction_can_be_reversed(store: DataStore):
    result = timeseries.aggregate_timeseries(
        store, ["station:a", "station:b"], "discharge_m3s", rank_descending=False
    )
    first = next(r for r in result["results"] if r["rank"] == 1)
    assert first["feature_id"] == "station:a"


def test_ranking_is_explained_in_the_notes(store: DataStore):
    result = timeseries.aggregate_timeseries(
        store, ["station:a", "station:b"], "discharge_m3s"
    )
    assert any("rank" in note.lower() for note in result["notes"])
