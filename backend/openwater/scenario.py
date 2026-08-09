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
  municipal_demand_mcm  DERIVED   real population x real AQUASTAT per-capita,
                                  but apportioned from a NATIONAL total, which
                                  the data does not actually support
  industrial_demand_mcm SIMULATED invented. Armenia publishes no per-marz
                                  industrial abstraction and the cadastre's
                                  permit register is not integrated.

The industrial figure is the honest weak point and is generated from a fixed
seed so it is at least reproducible. It is a placeholder for the cadastre's
water-use permits, which are real, per-settlement, and the right way to do
this properly.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

from .datastore import DataStore, to_metric
from shapely.geometry import shape

# Fraction of a marz's rainfall that plausibly becomes usable water rather than
# evaporating or transpiring. Armenia is semi-arid and mountainous; published
# runoff coefficients for such basins sit around 0.2-0.35. A single flat number
# across the country is a simplification, stated here rather than buried.
RUNOFF_COEFFICIENT = 0.28

# Mocked industrial withdrawal, litres per person per day, varied per marz so
# the map is not uniform. Bounds chosen to look plausible beside the real
# municipal figure, NOT derived from anything.
MOCK_INDUSTRIAL_LPD_MIN = 15.0
MOCK_INDUSTRIAL_LPD_MAX = 140.0


def _mock_industrial_lpd(marz_id: str, seed: str) -> float:
    """Deterministic pseudo-random industrial intensity for one marz.

    Hash-based rather than random() so the same marz gives the same number on
    every request and between machines — a scenario that changes each refresh
    is impossible to talk about in a demo.
    """
    digest = hashlib.sha256(f"{seed}:{marz_id}".encode()).digest()
    fraction = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF
    return MOCK_INDUSTRIAL_LPD_MIN + fraction * (MOCK_INDUSTRIAL_LPD_MAX - MOCK_INDUSTRIAL_LPD_MIN)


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


def water_balance(store: DataStore, year: int = 2023, seed: str = "openwater-demo") -> dict[str, Any]:
    """Per-marz supply-versus-demand scenario, for the heatmap.

    Returns one record per marz with each component and its provenance, plus a
    0-1 stress index the map colours by. High stress means modelled demand is
    large next to modelled available water — it does NOT mean the region has
    lost water, and nothing here measures that.
    """
    per_capita_m3, per_capita_year = _national_per_capita_m3(store)

    records: list[dict[str, Any]] = []
    missing_rainfall: list[str] = []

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
        municipal_mcm = (
            population * per_capita_m3 / 1_000_000.0
            if per_capita_m3 is not None and population else None
        )
        industrial_lpd = _mock_industrial_lpd(feature.id, seed)
        industrial_mcm = population * industrial_lpd * 365.0 / 1e9 if population else None

        demand_mcm = None
        if municipal_mcm is not None and industrial_mcm is not None:
            demand_mcm = municipal_mcm + industrial_mcm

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
            "municipal_demand_mcm": round(municipal_mcm, 2) if municipal_mcm is not None else None,
            "industrial_demand_mcm": round(industrial_mcm, 2) if industrial_mcm is not None else None,
            "industrial_lpd_mock": round(industrial_lpd, 1),
            "demand_mcm": round(demand_mcm, 2) if demand_mcm is not None else None,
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
        "status": "simulated",
        "year": year,
        "seed": seed,
        "headline": (
            "SCENARIO — not a measurement. Demand is apportioned from a national "
            "total and the industrial component is invented."
        ),
        "components": {
            "rainfall_supply_mcm": {
                "status": "derived",
                "from": "CHIRPS dekadal rainfall (real) x marz area (real)",
                "assumption": f"runoff coefficient {RUNOFF_COEFFICIENT} applied uniformly",
            },
            "population": {
                "status": "secondary",
                "from": "OpenStreetMap settlement population tags (real, ~90% coverage)",
            },
            "municipal_demand_mcm": {
                "status": "derived",
                "from": (
                    "real AQUASTAT national municipal withdrawal"
                    + (f" ({per_capita_year})" if per_capita_year else "")
                    + " divided by tagged population, multiplied back per marz"
                ),
                "assumption": "per-capita use is uniform across Armenia, which it is not",
            },
            "industrial_demand_mcm": {
                "status": "simulated",
                "from": "INVENTED. No per-marz industrial abstraction is published.",
                "assumption": (
                    f"{MOCK_INDUSTRIAL_LPD_MIN}-{MOCK_INDUSTRIAL_LPD_MAX} L/person/day, "
                    "seeded per marz so it is reproducible"
                ),
            },
        },
        "limitations": [
            "This does NOT show where water has been lost. It compares a modelled "
            "demand against modelled available rainfall for one year.",
            "Irrigation is roughly two thirds of Armenia's real withdrawal and is "
            "NOT included, so the Ararat valley's true pressure is understated.",
            "Demand is apportioned from a national figure by population. AQUASTAT "
            "totals cannot legitimately be broken down to a marz this way.",
            "Rainfall is a CHIRPS satellite estimate averaged over the marz, and "
            "ignores inflow from rivers rising outside it.",
            "The industrial component is invented and carries no evidential weight.",
            "The real version of this needs the State Water Cadastre's water-use "
            "permits, which record licensed abstraction per settlement.",
        ],
        "missing_rainfall_for": missing_rainfall,
        "marzes": records,
    }
