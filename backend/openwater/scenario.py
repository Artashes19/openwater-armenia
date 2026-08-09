"""A what-if water balance per marz. NOT an observation, and never stored as one.

This exists because a demo needs to show where water might be under pressure,
and Armenia publishes no per-marz water accounting. Everything here is either
computed from real rows or invented outright, and every component says which.

Deliberately kept out of the datastore. Nothing in this module writes to
observations*.csv, registers a source, or becomes a Feature. If it did, a
scenario number would become indistinguishable from a State Water Cadastre
measurement the moment someone forgot the difference — which is the exact
failure this project is built to avoid.

Component provenance, carried on every response:

  rainfall_supply_mcm   DERIVED   real CHIRPS rainfall x real marz area
  population            SECONDARY real OpenStreetMap population tags
  demand_mcm            OFFICIAL  Armstat reported water consumption per marz

Demand used to be invented — a national AQUASTAT total split by population,
plus a seeded industrial figure. Both are gone. Armstat publishes actual
per-marz consumption, including the agriculture column that dominates
Armenian water use, so the demand side is now official statistics.

What remains derived is the SUPPLY side: rainfall over the marz with a flat
runoff coefficient. It ignores rivers rising outside the marz, which is why
Yerevan looks extreme — a city is supplied by its river, not by rain falling
on it.
"""
from __future__ import annotations

import math
from typing import Any

from .datastore import DataStore, to_metric
from shapely.geometry import shape

# Fraction of a marz's rainfall that plausibly becomes usable water rather than
# evaporating or transpiring. Armenia is semi-arid and mountainous; published
# runoff coefficients for such basins sit around 0.2-0.35. A single flat number
# across the country is a simplification, stated here rather than buried.
RUNOFF_COEFFICIENT = 0.28

def _annual_rainfall_mm(store: DataStore, marz_id: str, year: int) -> float | None:
    """Real CHIRPS dekadal rainfall for that marz, summed over the year."""
    frame = store.observations_for([marz_id], "precip_dekad_mm")
    if frame.empty:
        return None
    in_year = frame[frame["timestamp"].dt.year == year]
    if in_year.empty:
        return None
    total = in_year["value"].dropna().sum()
    return float(total) if total > 0 else None


def _population(store: DataStore, marz_id: str) -> tuple[int, int, int]:
    """Tagged population in a marz, plus how many settlements did and did not tag it."""
    total = tagged = untagged = 0
    for feature in store.by_layer.get("settlements", []):
        if feature.properties.get("marz_feature_id") != marz_id:
            continue
        value = feature.properties.get("population")
        if isinstance(value, (int, float)) and value > 0:
            total += int(value)
            tagged += 1
        else:
            untagged += 1
    return total, tagged, untagged


def _official_use(store: DataStore, marz_id: str, metric: str, year: int) -> float | None:
    """Armstat reported figure for one marz, metric and year. Real, official."""
    frame = store.observations_for([marz_id], metric)
    if frame.empty:
        return None
    in_year = frame[frame["timestamp"].dt.year == year]
    if in_year.empty:
        return None
    value = in_year["value"].dropna()
    return float(value.iloc[-1]) if not value.empty else None


def _national_per_capita_m3(store: DataStore) -> tuple[float | None, int | None]:
    """Latest AQUASTAT municipal withdrawal per person per year, and its year."""
    frame = store.observations_for(None, "water_withdrawal_municipal_km3")
    if frame.empty:
        return None, None
    frame = frame.dropna(subset=["value"]).sort_values("timestamp")
    if frame.empty:
        return None, None
    latest = frame.iloc[-1]
    municipal_km3 = float(latest["value"])  # 10^9 m3/yr

    # Population denominator comes from the same settlement tags used per marz,
    # so the per-capita figure is consistent with what it is multiplied by.
    national_population = sum(
        int(f.properties["population"])
        for f in store.by_layer.get("settlements", [])
        if isinstance(f.properties.get("population"), (int, float))
        and f.properties["population"] > 0
    )
    if not national_population:
        return None, None
    return (municipal_km3 * 1e9) / national_population, int(latest["timestamp"].year)


def water_balance(store: DataStore, year: int = 2023, seed: str = "unused") -> dict[str, Any]:
    """Per-marz supply-versus-demand scenario, for the heatmap.

    Returns one record per marz with each component and its provenance, plus a
    0-1 stress index the map colours by. High stress means modelled demand is
    large next to modelled available water — it does NOT mean the region has
    lost water, and nothing here measures that.
    """
    per_capita_m3, per_capita_year = _national_per_capita_m3(store)

    records: list[dict[str, Any]] = []
    missing_rainfall: list[str] = []
    missing_demand: list[str] = []

    for feature in store.by_layer.get("admin", []):
        if feature.properties.get("admin_level") != "marz":
            continue

        metric_geom = to_metric(shape(feature.geometry))
        area_km2 = metric_geom.area / 1_000_000.0

        rainfall_mm = _annual_rainfall_mm(store, feature.id, year)
        if rainfall_mm is None:
            missing_rainfall.append(feature.name)

        # mm over km2 -> million m3:  mm * 1e-3 m * km2 * 1e6 m2 / 1e6
        supply_mcm = (
            rainfall_mm * area_km2 * RUNOFF_COEFFICIENT / 1000.0
            if rainfall_mm is not None else None
        )

        population, tagged, untagged = _population(store, feature.id)

        # Official Armstat consumption, not an apportioned national total.
        demand_mcm = _official_use(store, feature.id, "water_consumption_mcm", year)
        abstraction_mcm = _official_use(store, feature.id, "water_abstraction_mcm", year)
        transit_loss_mcm = _official_use(store, feature.id, "water_transit_loss_mcm", year)
        agriculture_mcm = _official_use(store, feature.id, "water_use_agriculture_mcm", year)
        drinking_mcm = _official_use(store, feature.id, "water_use_drinking_mcm", year)
        industry_mcm = _official_use(store, feature.id, "water_use_industry_mcm", year)
        if demand_mcm is None:
            missing_demand.append(feature.name)

        ratio = (
            demand_mcm / supply_mcm
            if demand_mcm is not None and supply_mcm not in (None, 0) else None
        )

        records.append({
            "feature_id": feature.id,
            "name": feature.name,
            "area_km2": round(area_km2, 1),
            "rainfall_mm": round(rainfall_mm, 1) if rainfall_mm is not None else None,
            "supply_mcm": round(supply_mcm, 2) if supply_mcm is not None else None,
            "population": population,
            "settlements_tagged": tagged,
            "settlements_untagged": untagged,
            "abstraction_mcm": abstraction_mcm,
            "transit_loss_mcm": transit_loss_mcm,
            "transit_loss_pct": (
                round(100.0 * transit_loss_mcm / abstraction_mcm, 1)
                if transit_loss_mcm is not None and abstraction_mcm else None
            ),
            "drinking_demand_mcm": drinking_mcm,
            "industry_demand_mcm": industry_mcm,
            "agriculture_demand_mcm": agriculture_mcm,
            "agriculture_share_pct": (
                round(100.0 * agriculture_mcm / demand_mcm, 1)
                if agriculture_mcm is not None and demand_mcm else None
            ),
            "demand_mcm": demand_mcm,
            "demand_supply_ratio": round(ratio, 4) if ratio is not None else None,
        })

    # Stress index rescales the ratio across the marzes actually computed, so
    # the map always has contrast. It is a RANKING, not an absolute threshold —
    # the darkest marz is the most stressed of these eleven, not "in crisis".
    #
    # Rescaled on a LOG axis. Yerevan's ratio is ~9 against ~0.03 for Vayots
    # Dzor: two orders of magnitude, so a linear scale puts Yerevan at 1.0 and
    # flattens every other marz to 0.00, which is a one-colour map that hides
    # the differences the heatmap exists to show.
    ratios = [r["demand_supply_ratio"] for r in records if r["demand_supply_ratio"] is not None]
    if ratios:
        logs = [math.log10(max(r, 1e-6)) for r in ratios]
        low, high = min(logs), max(logs)
    else:
        low, high = 0.0, 1.0
    span = (high - low) or 1.0
    for record in records:
        ratio = record["demand_supply_ratio"]
        record["stress_index"] = (
            round((math.log10(max(ratio, 1e-6)) - low) / span, 4) if ratio is not None else None
        )

    records.sort(key=lambda r: (r["demand_supply_ratio"] is None, -(r["demand_supply_ratio"] or 0)))

    return {
        "scenario": "water_balance",
        "status": "derived",
        "year": year,
        "headline": (
            "Official Armstat water use against rainfall-derived supply. "
            "Demand is measured; supply is modelled."
        ),
        "components": {
            "demand_mcm": {
                "status": "official",
                "from": "Armstat reported water consumption per marz",
                "assumption": "reported by water users to the statistical committee, not metered",
            },
            "rainfall_supply_mcm": {
                "status": "derived",
                "from": "CHIRPS dekadal rainfall (real) x marz area (real)",
                "assumption": f"runoff coefficient {RUNOFF_COEFFICIENT} applied uniformly",
            },
            "population": {
                "status": "secondary",
                "from": "OpenStreetMap settlement population tags (real, ~90% coverage)",
            },
        },
        "limitations": [
            "This does NOT show where water has been lost. It sets official use "
            "against a modelled estimate of locally available water.",
            "Supply counts only rainfall landing in the marz. Rivers rising "
            "elsewhere are ignored, which is why Yerevan — supplied by the "
            "Hrazdan — looks far more stressed than it is.",
            "The runoff coefficient is a single flat number for the whole country.",
            "Armstat figures are REPORTED by water users, not metered, and are "
            "not the same as the licensed volumes in the water-use permits.",
            "Abstraction exceeds consumption because water is lost in transit; "
            "the two are separate columns and must not be used interchangeably.",
        ],
        "missing_rainfall_for": missing_rainfall,
        "missing_demand_for": missing_demand,
        "marzes": records,
    }
