"""The sources added to widen the data bank, checked against the real snapshot.

These run on the committed data rather than fixtures, for the same reason
test_official_data.py does: the value of a source is that its numbers are real,
so a silent breakage in extraction has to fail here rather than surface as a
confidently wrong answer.

Each source gets three kinds of check where they apply:

  presence    the rows and features actually landed
  provenance  every row carries a registered source and an honest status
  plausibility values sit inside physically possible ranges
"""
from __future__ import annotations

import pytest

from openwater.datastore import DataStore

COUNTRY = "admin:adm0:the-republic-of-armenia"


def _has(store: DataStore, metric: str) -> bool:
    return not store.observations_for(None, metric).empty


# -- provenance, across everything -----------------------------------------

def test_every_observation_cites_a_registered_source(seed_store: DataStore):
    """A row pointing at an unregistered source id would strip its own audit trail."""
    cited = set(seed_store.observations["source_id"].dropna().unique())
    unknown = sorted(cited - set(seed_store.sources))
    assert not unknown, f"observations cite unregistered source ids: {unknown}"


def test_every_feature_cites_a_registered_source(seed_store: DataStore):
    unknown = sorted(
        {f.source_id for f in seed_store.features.values()} - set(seed_store.sources)
    )
    assert not unknown, f"features cite unregistered source ids: {unknown}"


def test_no_source_claims_simulated(seed_store: DataStore):
    """The project's standing promise: nothing in the snapshot is invented."""
    simulated = [s.id for s in seed_store.sources.values() if s.status == "simulated"]
    assert not simulated, f"simulated sources present: {simulated}"


def test_every_observation_metric_is_registered(seed_store: DataStore):
    """An unregistered metric reaches the agent with no unit and no description."""
    used = set(seed_store.observations["metric"].dropna().unique())
    unknown = sorted(used - set(seed_store.metrics))
    assert not unknown, f"observations use unregistered metrics: {unknown}"


def test_every_observation_has_a_unique_audit_id(seed_store: DataStore):
    ids = seed_store.observations["record_id"]
    assert ids.notna().all()
    assert ids.is_unique, "multiple source rows share one observation record_id"


# -- GHCN: real measuring stations -----------------------------------------

def test_gauges_are_separate_from_derived_stations(seed_store: DataStore):
    """The whole point of the gauges layer is that it is NOT the stations layer."""
    gauges = seed_store.by_layer["gauges"]
    stations = seed_store.by_layer["stations"]
    assert gauges, "no gauges loaded"
    assert {g.kind for g in gauges} == {"gauge"}
    assert {s.kind for s in stations} == {"station"}
    assert not {g.id for g in gauges} & {s.id for s in stations}


def test_gauges_sit_inside_armenia(seed_store: DataStore):
    for gauge in seed_store.by_layer["gauges"]:
        lon, lat = gauge.geometry["coordinates"]
        assert 43.0 <= lon <= 47.0, f"{gauge.id} longitude {lon} is outside Armenia"
        assert 38.5 <= lat <= 41.5, f"{gauge.id} latitude {lat} is outside Armenia"


def test_gauges_declare_whether_they_still_report(seed_store: DataStore):
    """Most Armenian stations went dark in 1988-1992; that has to be visible."""
    gauges = seed_store.by_layer["gauges"]
    flags = [g.properties.get("active") for g in gauges]
    assert all(isinstance(f, bool) for f in flags), "every gauge needs an active flag"
    assert any(flags), "no active gauge — the fetch window is probably wrong"
    assert not all(flags), "all gauges active — the inactive ones have been lost"


def test_only_active_gauges_carry_observations(seed_store: DataStore):
    """A silent record is honest; an invented one is not."""
    with_data = set(
        seed_store.observations_for(None, None)
        .loc[lambda d: d["source_id"] == "src-ghcn-daily", "feature_id"]
        .unique()
    )
    inactive = {
        g.id for g in seed_store.by_layer["gauges"] if not g.properties.get("active")
    }
    assert not with_data & inactive


@pytest.mark.parametrize(
    "metric,low,high",
    [
        ("temperature_mean_c", -45.0, 45.0),
        ("temperature_max_c", -40.0, 50.0),
        ("temperature_min_c", -50.0, 40.0),
        ("snow_depth_mm", 0.0, 5000.0),
    ],
)
def test_gauge_values_are_physically_plausible(
    seed_store: DataStore, metric: str, low: float, high: float
):
    """Catches a unit-scaling slip: GHCN stores tenths, so a missed 0.1 shows here."""
    values = seed_store.observations_for(None, metric)["value"].dropna()
    assert not values.empty, f"no {metric} rows"
    assert values.between(low, high).all(), (
        f"{metric} out of range: min={values.min()} max={values.max()}"
    )


# -- CHIRPS: rainfall against a long baseline -------------------------------

def test_rainfall_anomalies_attach_to_every_marz(seed_store: DataStore):
    marzes = {
        f.id for f in seed_store.by_layer["admin"]
        if f.properties.get("admin_level") == "marz"
    }
    frame = seed_store.observations_for(None, "precip_dekad_anomaly_pct")
    assert not frame.empty
    covered = set(frame["feature_id"].unique())
    assert marzes <= covered, f"marzes with no rainfall anomaly: {sorted(marzes - covered)}"


def test_rainfall_normals_are_present_alongside_actuals(seed_store: DataStore):
    """The baseline is the reason this source is here; without it it is just rain."""
    assert _has(seed_store, "precip_dekad_mm")
    assert _has(seed_store, "precip_dekad_normal_mm")
    assert _has(seed_store, "precip_3month_anomaly_pct")


def test_rainfall_values_are_non_negative(seed_store: DataStore):
    for metric in ("precip_dekad_mm", "precip_dekad_normal_mm", "precip_3month_mm"):
        values = seed_store.observations_for(None, metric)["value"].dropna()
        assert (values >= 0).all(), f"{metric} has negative rainfall"


def test_anomaly_of_one_hundred_means_normal(seed_store: DataStore):
    """Sanity on the unit: rfq is a percentage of normal, not a difference."""
    frame = seed_store.observations_for(None, "precip_dekad_anomaly_pct")
    values = frame["value"].dropna()
    assert values.median() > 50, "anomalies look like differences, not percentages"
    assert values.median() < 200


# -- AQUASTAT: national water use ------------------------------------------

def test_national_withdrawal_attaches_to_the_country(seed_store: DataStore):
    frame = seed_store.observations_for([COUNTRY], "water_withdrawal_total_km3")
    assert len(frame) >= 10
    assert frame["value"].dropna().between(0.5, 10.0).all()


def test_aquastat_status_varies_with_its_own_symbol(seed_store: DataStore):
    """FAO marks official, estimated and imputed values; flattening them would lie."""
    frame = seed_store.observations["status"][
        seed_store.observations["source_id"] == "src-aquastat-armenia"
    ]
    assert set(frame.unique()) >= {"official", "secondary"}


def test_sector_withdrawals_do_not_exceed_the_total(seed_store: DataStore):
    """An arithmetic check the agent should never have to do itself."""
    total = seed_store.observations_for([COUNTRY], "water_withdrawal_total_km3")
    total = total.set_index(total["timestamp"])["value"]
    for metric in (
        "water_withdrawal_agriculture_km3",
        "water_withdrawal_industry_km3",
        "water_withdrawal_municipal_km3",
    ):
        part = seed_store.observations_for([COUNTRY], metric)
        part = part.set_index(part["timestamp"])["value"]
        shared = total.index.intersection(part.index)
        assert not shared.empty, f"{metric} shares no year with the total"
        # A small tolerance: the parts come from different AQUASTAT series.
        assert (part[shared] <= total[shared] * 1.05).all(), f"{metric} exceeds the total"


# -- Groundwater and Yerevan infrastructure ---------------------------------

def test_groundwater_separates_aquifers_from_zone_lines(seed_store: DataStore):
    """Counting a boundary line as an aquifer would overstate the resource."""
    subtypes = {f.properties.get("subtype") for f in seed_store.by_layer["groundwater"]}
    assert {"aquifer", "zone"} <= subtypes
    aquifers = [
        f for f in seed_store.by_layer["groundwater"]
        if f.properties.get("subtype") == "aquifer"
    ]
    assert all(f.geometry["type"] in {"Polygon", "MultiPolygon"} for f in aquifers)


def test_sewerage_service_gap_is_represented(seed_store: DataStore):
    """Sewered-and-connected vs unsewered is the point of the Yerevan data."""
    subtypes = {f.properties.get("subtype") for f in seed_store.by_layer["utilities"]}
    assert {"sewer", "sewer_connected", "sewer_unconnected", "unsewered_area"} <= subtypes


def test_yerevan_features_sit_inside_yerevan(seed_store: DataStore):
    """A projection slip on the municipality's custom CRS would land these abroad."""
    from shapely.geometry import shape

    for layer in ("utilities", "districts"):
        for feature in seed_store.by_layer[layer]:
            minx, miny, maxx, maxy = shape(feature.geometry).bounds
            assert 44.2 <= minx <= 44.8, f"{feature.id} longitude {minx} is not in Yerevan"
            assert 40.0 <= miny <= 40.4, f"{feature.id} latitude {miny} is not in Yerevan"


# -- Lake Sevan water quality ----------------------------------------------

SEVAN = "lake:lake-sevan:36956"


def test_water_quality_classes_are_in_the_published_range(seed_store: DataStore):
    """1-5 ordinal. Anything else means the Armenian ordinal parsing has slipped."""
    values = seed_store.observations_for([SEVAN], "water_quality_class")["value"].dropna()
    assert not values.empty, "no water-quality rows"
    assert values.between(1, 5).all(), f"classes outside 1-5: {sorted(values.unique())}"
    assert (values == values.round()).all(), "classes must be whole numbers"


def test_water_quality_is_marked_official_and_declared_ordinal(seed_store: DataStore):
    frame = seed_store.observations_for([SEVAN], "water_quality_class")
    assert set(frame["status"]) == {"official"}
    metric = seed_store.metrics["water_quality_class"]
    # An ordinal class read as "higher is better" would invert every answer.
    assert metric.higher_is_better is False
    assert metric.unit == "class"


def test_water_quality_months_are_distinct(seed_store: DataStore):
    """The workbook names most sheets without a year; a slip collapses months."""
    stamps = seed_store.observations_for([SEVAN], "water_quality_class")["timestamp"]
    assert stamps.dt.to_period("M").nunique() >= 13


def test_all_twelve_yerevan_districts_are_present(seed_store: DataStore):
    districts = seed_store.by_layer["districts"]
    assert len(districts) == 12
    assert all(d.properties.get("parent_admin_id") == "admin:adm1:yerevan" for d in districts)


# -- scenario heatmap -------------------------------------------------------
# The scenario is the one place invented numbers exist. These tests exist to
# keep it quarantined: it must never leak into the observation store, and it
# must never stop declaring itself simulated.

def test_scenario_is_not_in_the_observation_store(seed_store: DataStore):
    """A mocked figure must not be reachable as a measurement."""
    from openwater.scenario import water_balance

    water_balance(seed_store, year=2023)
    metrics = set(seed_store.observations["metric"].unique())
    for invented in ("demand_supply_ratio", "stress_index"):
        assert invented not in metrics
    assert "src-scenario" not in seed_store.sources
    assert not any("scenario" in s.lower() for s in seed_store.sources)


def test_scenario_demand_is_official_and_supply_is_derived(seed_store: DataStore):
    """Demand became real Armstat statistics; only supply is still modelled."""
    from openwater.scenario import water_balance

    result = water_balance(seed_store, year=2023)
    assert result["status"] == "derived"
    assert result["components"]["demand_mcm"]["status"] == "official"
    assert result["components"]["rainfall_supply_mcm"]["status"] == "derived"
    # Nothing invented survives.
    assert not any(c.get("status") == "simulated" for c in result["components"].values())
    assert len(result["limitations"]) >= 4
    assert not result["missing_demand_for"], result["missing_demand_for"]


def test_scenario_is_reproducible(seed_store: DataStore):
    """No invented component left, so the seed must no longer change anything."""
    from openwater.scenario import water_balance

    first = water_balance(seed_store, year=2023, seed="fixed")
    assert water_balance(seed_store, year=2023, seed="fixed")["marzes"] == first["marzes"]
    assert water_balance(seed_store, year=2023, seed="other")["marzes"] == first["marzes"]


def test_ararat_ranks_high_now_that_irrigation_is_counted(seed_store: DataStore):
    """The regression this source fixed.

    With demand apportioned by population, Ararat came 10th of 11 — the marz
    that uses more water than any other in Armenia, almost all of it for
    irrigation, was ranked as barely stressed.
    """
    from openwater.scenario import water_balance

    ranked = [m["name"] for m in water_balance(seed_store, year=2023)["marzes"]]
    assert ranked.index("Ararat") <= 2, ranked
    assert ranked.index("Armavir") <= 2, ranked


def test_scenario_covers_every_marz_with_real_inputs(seed_store: DataStore):
    from openwater.scenario import water_balance

    result = water_balance(seed_store, year=2023)
    assert len(result["marzes"]) == 11
    assert not result["missing_rainfall_for"], result["missing_rainfall_for"]
    for record in result["marzes"]:
        assert record["population"] > 0, record["name"]
        assert record["supply_mcm"] and record["supply_mcm"] > 0, record["name"]
        assert 0.0 <= record["stress_index"] <= 1.0
