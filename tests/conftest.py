"""Fixtures.

``store`` is a tiny synthetic dataset with hand-placed geometry, so spatial and
temporal assertions can be exact. ``seed_store`` is the real committed snapshot,
used where a test needs to prove the shipped data actually works.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from openwater.config import get_settings
from openwater.datastore import DataStore

# Two points 0.1 degrees of longitude apart at latitude 40 are ~8.5 km apart.
STATION_A = (44.00, 40.00)
STATION_B = (44.10, 40.00)


def _feature_collection(features: list[dict]) -> dict:
    return {"type": "FeatureCollection", "features": features}


def _reach(
    name: str,
    coordinates: list[list[float]],
    next_down: str | None,
    catchment: float,
    discharge: float,
    order: int,
) -> dict:
    return {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coordinates},
        "properties": {
            "id": f"reach:{name}",
            "kind": "reach",
            "name": f"Reach {name}",
            "source_id": "src-test-real",
            "next_down_id": f"reach:{next_down}" if next_down else None,
            "main_river_id": 1,
            "catchment_km2": catchment,
            "discharge_avg_m3s": discharge,
            "stream_order": order,
            "length_km": 5.0,
        },
    }


@pytest.fixture(scope="session")
def fixture_seed_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    seed = tmp_path_factory.mktemp("seed")

    (seed / "admin.geojson").write_text(json.dumps(_feature_collection([
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[
                [43.5, 39.5], [45.5, 39.5], [45.5, 41.0], [43.5, 41.0], [43.5, 39.5],
            ]]},
            "properties": {"id": "admin:test:region", "kind": "admin",
                           "name": "Test Marz", "source_id": "src-test-real",
                           "admin_level": "marz"},
        },
    ])))

    # A river crossing the test region horizontally at latitude 40.
    (seed / "rivers.geojson").write_text(json.dumps(_feature_collection([
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[43.9, 40.0], [44.3, 40.0]]},
            "properties": {"id": "river:test", "kind": "river",
                           "name": "Test River", "source_id": "src-test-real"},
        },
    ])))

    (seed / "lakes.geojson").write_text(json.dumps(_feature_collection([
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[
                [44.00, 40.20], [44.05, 40.20], [44.05, 40.25], [44.00, 40.25], [44.00, 40.20],
            ]]},
            "properties": {"id": "lake:test", "kind": "lake",
                           "name": "Test Lake", "source_id": "src-test-real"},
        },
    ])))

    # One reservoir near station A, one far from every station.
    (seed / "reservoirs.geojson").write_text(json.dumps(_feature_collection([
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[
                [44.01, 40.00], [44.02, 40.00], [44.02, 40.01], [44.01, 40.01], [44.01, 40.00],
            ]]},
            "properties": {"id": "reservoir:near", "kind": "reservoir",
                           "name": "Near Reservoir", "source_id": "src-test-real"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[
                [45.00, 40.80], [45.01, 40.80], [45.01, 40.81], [45.00, 40.81], [45.00, 40.80],
            ]]},
            "properties": {"id": "reservoir:far", "kind": "reservoir",
                           "name": "Far Reservoir", "source_id": "src-test-real"},
        },
    ])))

    (seed / "stations.geojson").write_text(json.dumps(_feature_collection([
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": list(STATION_A)},
            "properties": {"id": "station:a", "kind": "station",
                           "name": "Station A", "source_id": "src-test-derived"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": list(STATION_B)},
            "properties": {"id": "station:b", "kind": "station",
                           "name": "Station B", "source_id": "src-test-derived"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [44.05, 40.05]},
            "properties": {"id": "station:no-data", "kind": "station",
                           "name": "Station With No Data", "source_id": "src-test-derived"},
        },
    ])))

    # A miniature flow network with a known shape:
    #
    #   reach:head-a (10 km2) ─┐
    #                          ├─> reach:mid (60 km2) ─> reach:outlet (200 km2)
    #   reach:head-b (15 km2) ─┘
    #
    # reach:isolated belongs to a different system and must never appear in a
    # trace from the ones above.
    (seed / "reaches.geojson").write_text(json.dumps(_feature_collection([
        _reach("head-a", [[43.98, 40.02], [44.00, 40.01]], "mid", 10.0, 0.2, 1),
        _reach("head-b", [[44.02, 40.02], [44.00, 40.01]], "mid", 15.0, 0.3, 1),
        _reach("mid", [[44.00, 40.01], [44.05, 40.00]], "outlet", 60.0, 1.1, 2),
        _reach("outlet", [[44.05, 40.00], [44.12, 40.00]], None, 200.0, 4.5, 3),
        _reach("isolated", [[45.00, 40.80], [45.05, 40.82]], None, 30.0, 0.6, 1),
    ])))

    (seed / "sources.json").write_text(json.dumps([
        {"id": "src-test-real", "name": "Test real geometry", "organization": "Test",
         "url": "https://example.invalid/real", "retrieved_at": "2026-01-01",
         "status": "secondary"},
        {"id": "src-test-derived", "name": "Test derived positions", "organization": "Test",
         "url": "https://example.invalid/derived", "retrieved_at": "2026-01-01",
         "status": "derived"},
        {"id": "src-test-sim", "name": "Test simulated values", "organization": "Test",
         "url": "https://example.invalid/sim", "retrieved_at": "2026-01-01",
         "status": "simulated"},
        {"id": "src-test-permits", "name": "Test permit register", "organization": "Test",
         "url": "https://example.invalid/permits", "retrieved_at": "2026-01-01",
         "status": "official"},
    ]))

    # Two metrics with DIFFERENT units, so the unit-mismatch guard on
    # compare_metrics can be tested without reaching for the real snapshot.
    (seed / "metrics.json").write_text(json.dumps([
        {"key": "discharge_m3s", "label": "Discharge", "unit": "m3/s",
         "description": "Test metric."},
        {"key": "level_m", "label": "Level", "unit": "m",
         "description": "Test metric in a different unit."},
        {"key": "target_level_m", "label": "Target level", "unit": "m",
         "description": "Test metric, same unit as level_m, different meaning."},
    ]))

    # Station A: recent mean 5, previous mean 10 -> a clean -50% decline.
    # Station B: recent mean 10, previous mean 10 -> stable.
    # Station B also carries one explicitly missing value, which must not be
    # read as a zero. Station "no-data" has no rows at all.
    rows = []
    def add(feature_id: str, day: str, value: str,
            metric: str = "discharge_m3s", unit: str = "m3/s") -> None:
        rows.append({
            "id": f"obs:{feature_id}:{metric}:{day}", "feature_id": feature_id,
            "metric": metric, "timestamp": day, "value": value,
            "unit": unit, "source_id": "src-test-sim", "status": "simulated",
        })

    for day in ("2025-01-05", "2025-01-15", "2025-01-25"):
        add("station:a", day, "10")
        add("station:b", day, "10")
    for day in ("2025-02-05", "2025-02-15", "2025-02-25"):
        add("station:a", day, "5")
        add("station:b", day, "10")
    add("station:b", "2025-02-27", "")  # explicitly missing

    # A level and its target, in metres — the Sevan-shaped comparison.
    add("station:a", "2025-06-30", "1900.22", "level_m", "m")
    add("station:a", "2025-06-30", "1901.29", "target_level_m", "m")
    add("station:a", "2024-06-30", "1900.00", "level_m", "m")

    with (seed / "observations.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "feature_id", "metric", "timestamp",
                                                    "value", "unit", "source_id", "status"])
        writer.writeheader()
        writer.writerows(rows)

    permit_columns = [
        "permit_id", "permit_number", "holder_name", "permit_type", "valid_from",
        "valid_to", "basin", "intake_resource_name", "intake_resource_type",
        "intake_location", "use_location", "purpose",
        "permitted_abstraction_m3_year", "permitted_abstraction_l_s",
        "discharge_resource_name", "permitted_discharge_m3_year",
        "permitted_discharge_l_s", "location_precision", "source_id", "status",
        "retrieved_at",
    ]
    permit_rows = [
        {
            "permit_id": "permit:test-a", "permit_number": "0042",
            "holder_name": "Alpha Water", "permit_type": "New",
            "valid_from": "2024-01-01", "valid_to": "2026-12-31", "basin": "Hrazdan",
            "intake_resource_name": "Well A", "intake_resource_type": "Groundwater",
            "intake_location": "Yerevan Shengavit", "use_location": "Yerevan Shengavit",
            "purpose": "Industrial", "permitted_abstraction_m3_year": "1000",
            "permitted_abstraction_l_s": "2", "discharge_resource_name": "",
            "permitted_discharge_m3_year": "", "permitted_discharge_l_s": "",
            "location_precision": "text_only", "source_id": "src-test-permits",
            "status": "official", "retrieved_at": "2026-01-01",
        },
        {
            "permit_id": "permit:test-b", "permit_number": "0042",
            "holder_name": "Alpha Water", "permit_type": "Extended",
            "valid_from": "2025-01-01", "valid_to": "2028-12-31", "basin": "Hrazdan",
            "intake_resource_name": "River intake", "intake_resource_type": "Surface",
            "intake_location": "Yerevan Kentron", "use_location": "Yerevan Kentron",
            "purpose": "Irrigation", "permitted_abstraction_m3_year": "2000",
            "permitted_abstraction_l_s": "3", "discharge_resource_name": "Collector",
            "permitted_discharge_m3_year": "500", "permitted_discharge_l_s": "0.5",
            "location_precision": "text_only", "source_id": "src-test-permits",
            "status": "official", "retrieved_at": "2026-01-01",
        },
        {
            "permit_id": "permit:test-c", "permit_number": "9",
            "holder_name": "Beta Gardens", "permit_type": "New",
            "valid_from": "2027-01-01", "valid_to": "2029-12-31", "basin": "Hrazdan",
            "intake_resource_name": "Well C", "intake_resource_type": "Groundwater",
            "intake_location": "Yerevan Avan", "use_location": "",
            "purpose": "Irrigation", "permitted_abstraction_m3_year": "",
            "permitted_abstraction_l_s": "", "discharge_resource_name": "",
            "permitted_discharge_m3_year": "", "permitted_discharge_l_s": "",
            "location_precision": "text_only", "source_id": "src-test-permits",
            "status": "official", "retrieved_at": "2026-01-01",
        },
    ]
    with (seed / "permits_yerevan.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=permit_columns)
        writer.writeheader()
        writer.writerows(permit_rows)

    return seed


@pytest.fixture(scope="session")
def store(fixture_seed_dir: Path) -> DataStore:
    return DataStore(fixture_seed_dir)


@pytest.fixture(scope="session")
def seed_store() -> DataStore:
    """The real committed snapshot under data/seed."""
    return DataStore(get_settings().seed_dir)


@pytest.fixture
def region_covering_stations() -> dict:
    """A box around station A and B but excluding the far reservoir."""
    return {
        "type": "Polygon",
        "coordinates": [[
            [43.95, 39.95], [44.15, 39.95], [44.15, 40.10], [43.95, 40.10], [43.95, 39.95],
        ]],
    }
