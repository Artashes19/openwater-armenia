"""The State Water Cadastre data, against the committed snapshot.

These run on real data rather than fixtures, because the point of the source is
that it is authoritative: if the extraction silently breaks, the app would start
answering Sevan questions with nothing, and no fixture would notice.
"""
from __future__ import annotations

import pandas as pd
import pytest

from openwater.datastore import DataStore
from openwater.tools import timeseries

SEVAN = "lake:lake-sevan:36956"


def _cadastre_present(store: DataStore) -> bool:
    return not store.observations_for([SEVAN], "lake_level_m").empty


def test_sevan_has_official_level_data(seed_store: DataStore):
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    frame = seed_store.observations_for([SEVAN], "lake_level_m")
    assert len(frame) >= 10
    assert set(frame["status"]) == {"official"}


# Bodies whose published figures may carry status "official". The point of the
# allowlist is that "official" has to be earned by the publisher being a public
# authority — it is not a label a fetch script can award itself.
OFFICIAL_PUBLISHERS = (
    "Ministry of Environment",
    "Yerevan Municipality",
    "Food and Agriculture Organization",
    "Statistical Committee of the Republic of Armenia",
    "Public Services Regulatory Commission",
    "RA Water Committee",
)


def test_official_status_reaches_the_source_catalogue(seed_store: DataStore):
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    official = [s for s in seed_store.sources.values() if s.status == "official"]
    assert official, "no official source registered"
    for source in official:
        assert source.url
        assert source.retrieved_at
        assert any(body in source.organization for body in OFFICIAL_PUBLISHERS), (
            f"{source.id} claims official status but '{source.organization}' is not "
            f"a recognised public authority — add it deliberately or lower the status"
        )


def test_sevan_levels_are_physically_plausible(seed_store: DataStore):
    """Sevan sits at roughly 1900 m; a parsing slip would break this fast."""
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    values = seed_store.observations_for([SEVAN], "lake_level_m")["value"].dropna()
    assert values.between(1895.0, 1910.0).all(), f"implausible levels: {sorted(values)[:5]}"


def test_legally_required_level_is_available_and_distinct(seed_store: DataStore):
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    required = seed_store.observations_for([SEVAN], "lake_level_required_m")
    assert len(required) >= 10
    # The Law's schedule rises year on year; it is not a copy of the actual level.
    actual = seed_store.observations_for([SEVAN], "lake_level_m")
    assert not required["value"].equals(actual["value"])


def test_compliance_gap_is_computable(seed_store: DataStore):
    """The headline fact: actual level against the level the Law requires."""
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    frame = seed_store.observations
    year = "2025-12-31"
    actual = frame[(frame.feature_id == SEVAN) & (frame.metric == "lake_level_m")
                   & (frame.timestamp == year)]["value"]
    required = frame[(frame.feature_id == SEVAN) & (frame.metric == "lake_level_required_m")
                     & (frame.timestamp == year)]["value"]
    assert len(actual) == 1 and len(required) == 1
    gap = float(actual.iloc[0]) - float(required.iloc[0])
    # Published figures put the lake about a metre below its required level.
    assert -3.0 < gap < 0.0, f"unexpected compliance gap: {gap}"


def test_reservoirs_carry_official_fill(seed_store: DataStore):
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    fill = seed_store.observations[seed_store.observations["metric"] == "reservoir_fill_mcm"]
    assert len(fill) > 0
    for feature_id in fill["feature_id"].unique():
        feature = seed_store.feature(feature_id)
        assert feature is not None, f"fill row points at unknown feature {feature_id}"
        assert feature.layer == "reservoirs"


def test_official_and_modelled_values_stay_distinguishable(seed_store: DataStore):
    """Both statuses coexist; nothing may blur them."""
    statuses = set(seed_store.observations["status"])
    assert "secondary" in statuses
    if _cadastre_present(seed_store):
        assert "official" in statuses
    assert "simulated" not in statuses


def test_aggregation_over_official_data_reports_its_status(seed_store: DataStore):
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    result = timeseries.aggregate_timeseries(seed_store, [SEVAN], "lake_level_m")
    record = result["results"][0]
    assert record["available"] is True
    assert record["observation_status_counts"] == {"official": record["n_observations"]}
    # An official source must not trigger the simulated-data warning.
    assert not any("simulated" in note.lower() for note in result["notes"])


def test_sevan_levels_are_quoted_with_their_dates(seed_store: DataStore):
    """Regression: the agent once reported the right levels on the wrong dates.

    The 2025 year-end value is LOWER than the August spot reading, so a caller
    that mixes them up also reverses the direction of change.
    """
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    result = timeseries.aggregate_timeseries(seed_store, [SEVAN], "lake_level_m")
    points = {p["timestamp"]: p["value"] for p in result["results"][0]["points"]}

    assert points["2025-08-07"] == pytest.approx(1900.59, abs=0.01)
    assert points["2025-12-31"] == pytest.approx(1900.22, abs=0.01)
    assert points["2025-12-31"] < points["2025-08-07"], "the level fell over 2025"


def test_current_year_figures_are_not_stamped_as_year_end(seed_store: DataStore):
    """Regression: the cadastre's current-year column is year-to-date.

    Stamping it 31 December made a partial figure read as a completed year.
    """
    if not _cadastre_present(seed_store):
        pytest.skip("cadastre snapshot not built in this checkout")
    from datetime import date

    frame = seed_store.observations
    official = frame[frame["status"] == "official"]
    this_year = date.today().year

    current = official[official["timestamp"].dt.year >= this_year]
    for stamp in current["timestamp"].unique():
        as_date = pd.Timestamp(stamp).date()
        assert not (as_date.month == 12 and as_date.day == 31), (
            f"{as_date} claims a completed year that has not finished"
        )
        assert as_date <= date.today(), f"{as_date} is in the future"


def test_loaded_observations_use_the_canonical_columns(seed_store: DataStore):
    """The loader normalises every source file to this internal contract."""
    expected = {
        "record_id", "feature_id", "metric", "timestamp", "value", "unit",
        "source_id", "status",
    }
    assert set(seed_store.observations.columns) == expected
