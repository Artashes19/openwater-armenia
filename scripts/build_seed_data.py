#!/usr/bin/env python3
"""Turn the raw downloads into the small demo snapshots under data/seed/.

Reads   $OPENWATER_DATA_ROOT/raw   (written by scripts/fetch_raw_data.py)
Writes  $OPENWATER_DATA_ROOT/work  full-resolution intermediates
        data/seed/                 simplified, demo-ready snapshots (committed)

Provenance rules enforced here:
  * boundaries, rivers, lakes and reservoirs keep their real upstream source;
  * station locations are DERIVED (snapped to real rivers near real towns) and
    are labelled as such — OSM has no water-monitoring network for Armenia;
  * all observations are SIMULATED and labelled as such.

Deterministic: the simulator is seeded, so re-running reproduces byte-identical
observations.

    python scripts/build_seed_data.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, nearest_points, polygonize, transform, unary_union

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"
WORK = DATA_ROOT / "work"
SEED = REPO_ROOT / "data" / "seed"

RETRIEVED = date.today().isoformat()
SEED_RNG = 20260808  # fixed so simulated data is reproducible

TO_METRIC = Transformer.from_crs("EPSG:4326", "EPSG:32638", always_xy=True)
TO_WGS84 = Transformer.from_crs("EPSG:32638", "EPSG:4326", always_xy=True)

# Geometry simplification, in degrees. ~30 m — invisible at demo zoom levels
# but cuts the committed snapshot size by roughly an order of magnitude.
SIMPLIFY_RIVER = 0.0003
SIMPLIFY_POLYGON = 0.0002
COORD_PRECISION = 5

# Station derivation
STATION_MAX_DIST_M = 6000.0   # town must be within this of the river
MIN_RIVER_LENGTH_KM = 8.0     # ignore very short named stretches

# Observation simulation
OBS_START = date(2024, 1, 1)
OBS_END = date(2025, 12, 31)
OBS_STEP_DAYS = 3


# --------------------------------------------------------------------------
# OSM -> shapely
# --------------------------------------------------------------------------
def way_coords(element: dict[str, Any]) -> list[tuple[float, float]]:
    return [(p["lon"], p["lat"]) for p in element.get("geometry") or []]


def way_to_line(element: dict[str, Any]) -> LineString | None:
    coords = way_coords(element)
    if len(coords) < 2:
        return None
    return LineString(coords)


def way_to_polygon(element: dict[str, Any]) -> Polygon | None:
    coords = way_coords(element)
    if len(coords) < 4:
        return None
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    try:
        poly = Polygon(coords)
    except Exception:  # noqa: BLE001 - malformed ring
        return None
    return poly if poly.is_valid else poly.buffer(0)


def relation_to_polygon(element: dict[str, Any]) -> BaseGeometry | None:
    """Assemble an OSM multipolygon relation from its member ways."""
    outer_lines, inner_lines = [], []
    for member in element.get("members") or []:
        coords = [(p["lon"], p["lat"]) for p in member.get("geometry") or []]
        if len(coords) < 2:
            continue
        (inner_lines if member.get("role") == "inner" else outer_lines).append(LineString(coords))

    outers = list(polygonize(unary_union(outer_lines))) if outer_lines else []
    if not outers:
        return None
    inners = list(polygonize(unary_union(inner_lines))) if inner_lines else []

    geom: BaseGeometry = unary_union(outers)
    if inners:
        geom = geom.difference(unary_union(inners))
    if not geom.is_valid:
        geom = geom.buffer(0)
    return geom if not geom.is_empty else None


def tag_name(tags: dict[str, str]) -> tuple[str, str | None]:
    """Return (display name, Armenian name). Prefers an English label."""
    hy = tags.get("name:hy") or (tags.get("name") if _is_armenian(tags.get("name", "")) else None)
    display = tags.get("name:en") or tags.get("int_name") or tags.get("name") or "Unnamed"
    return display, hy


def _is_armenian(text: str) -> bool:
    return any("԰" <= ch <= "֏" for ch in text)


def round_geometry(geom: BaseGeometry, precision: int = COORD_PRECISION) -> dict[str, Any]:
    # np.round keeps shapely on its vectorised path, which matters for the
    # multi-thousand-vertex river geometries.
    def _round(x: Any, y: Any, z: Any = None) -> tuple[Any, Any]:
        return np.round(x, precision), np.round(y, precision)

    return mapping(transform(_round, geom))


def metric_length_km(geom: BaseGeometry) -> float:
    return transform(TO_METRIC.transform, geom).length / 1000.0


def metric_area_km2(geom: BaseGeometry) -> float:
    return transform(TO_METRIC.transform, geom).area / 1_000_000.0


def write_geojson(path: Path, features: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  wrote {path.relative_to(REPO_ROOT) if REPO_ROOT in path.parents else path} "
          f"({len(features)} features, {path.stat().st_size:,} bytes)")


# --------------------------------------------------------------------------
# Layer builders
# --------------------------------------------------------------------------
def build_admin() -> list[dict[str, Any]]:
    print("\n[admin] administrative boundaries")
    features: list[dict[str, Any]] = []

    for level, source_id, kind_label in (
        ("adm0", "src-geoboundaries-adm0", "country"),
        ("adm1", "src-geoboundaries-adm1", "marz"),
    ):
        path = RAW / f"gb_{level}.geojson"
        if not path.exists():
            continue
        collection = json.loads(path.read_text())
        for raw in collection["features"]:
            geom = shape(raw["geometry"])
            if not geom.is_valid:
                geom = geom.buffer(0)
            geom = geom.simplify(SIMPLIFY_POLYGON, preserve_topology=True)
            name = raw["properties"].get("shapeName", "Unknown")
            features.append(
                {
                    "type": "Feature",
                    "geometry": round_geometry(geom),
                    "properties": {
                        "id": f"admin:{level}:{_slug(name)}",
                        "kind": "admin",
                        "name": name,
                        "name_hy": None,
                        "source_id": source_id,
                        "admin_level": kind_label,
                        "area_km2": round(metric_area_km2(geom), 2),
                    },
                }
            )
    return features


def build_rivers() -> tuple[list[dict[str, Any]], dict[str, BaseGeometry]]:
    print("\n[rivers] named rivers, merged by name")
    elements = json.loads((RAW / "osm_rivers.json").read_text())["elements"]

    by_name: dict[str, dict[str, Any]] = defaultdict(lambda: {"lines": [], "tags": {}})
    for element in elements:
        if element["type"] != "way":
            continue
        tags = element.get("tags") or {}
        display, _ = tag_name(tags)
        if display == "Unnamed":
            continue
        line = way_to_line(element)
        if line is None:
            continue
        by_name[display]["lines"].append(line)
        by_name[display]["tags"].update(tags)

    features: list[dict[str, Any]] = []
    full_geoms: dict[str, BaseGeometry] = {}
    taken: set[str] = set()

    for display, payload in sorted(by_name.items()):
        union = unary_union(payload["lines"])
        # linemerge rejects a bare LineString, which is what a single-segment
        # river unions down to.
        merged = union if union.geom_type == "LineString" else linemerge(union)
        if merged.is_empty:
            continue
        length_km = metric_length_km(merged)
        if length_km < MIN_RIVER_LENGTH_KM:
            continue

        tags = payload["tags"]
        _, hy = tag_name(tags)
        feature_id = _unique(f"river:{_slug(display)}", taken)
        full_geoms[feature_id] = merged

        simplified = merged.simplify(SIMPLIFY_RIVER, preserve_topology=True)
        features.append(
            {
                "type": "Feature",
                "geometry": round_geometry(simplified),
                "properties": {
                    "id": feature_id,
                    "kind": "river",
                    "name": display,
                    "name_hy": hy,
                    "source_id": "src-osm-rivers",
                    "length_km": round(length_km, 2),
                    "segment_count": len(payload["lines"]),
                },
            }
        )

    print(f"  {len(by_name)} named rivers -> {len(features)} kept (>= {MIN_RIVER_LENGTH_KM} km)")
    return features, full_geoms


def build_waterbodies() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    print("\n[waterbodies] lakes and reservoirs")
    elements = json.loads((RAW / "osm_waterbodies.json").read_text())["elements"]

    lakes: list[dict[str, Any]] = []
    reservoirs: list[dict[str, Any]] = []

    for element in elements:
        tags = element.get("tags") or {}
        display, hy = tag_name(tags)
        if display == "Unnamed":
            continue

        if element["type"] == "way":
            geom = way_to_polygon(element)
        else:
            geom = relation_to_polygon(element)
        if geom is None or geom.is_empty:
            continue

        water_type = tags.get("water") or tags.get("landuse") or "lake"
        is_reservoir = water_type == "reservoir" or tags.get("landuse") == "reservoir"
        kind = "reservoir" if is_reservoir else "lake"

        area_km2 = metric_area_km2(geom)
        simplified = geom.simplify(SIMPLIFY_POLYGON, preserve_topology=True)
        if simplified.is_empty:
            simplified = geom

        feature = {
            "type": "Feature",
            "geometry": round_geometry(simplified),
            "properties": {
                "id": f"{kind}:{_slug(display)}:{element['id']}",
                "kind": kind,
                "name": display,
                "name_hy": hy,
                "source_id": "src-osm-waterbodies",
                "water_type": water_type,
                "area_km2": round(area_km2, 4),
            },
        }
        (reservoirs if is_reservoir else lakes).append(feature)

    print(f"  {len(lakes)} lakes/ponds, {len(reservoirs)} reservoirs")
    return lakes, reservoirs


def build_stations(river_geoms: dict[str, BaseGeometry]) -> list[dict[str, Any]]:
    """Derive observation points: real towns snapped onto real river geometry.

    OSM's Armenian `monitoring_station` nodes are seismic, weather and air
    quality — there is no public water-gauge layer — so these positions are
    derived and labelled as such rather than presented as an official network.
    """
    print("\n[stations] derived observation points (towns snapped to rivers)")
    settlements = json.loads((RAW / "osm_settlements.json").read_text())["elements"]

    river_metric = {fid: transform(TO_METRIC.transform, geom) for fid, geom in river_geoms.items()}

    features: list[dict[str, Any]] = []
    used_names: set[str] = set()

    for node in sorted(settlements, key=lambda e: e["id"]):
        tags = node.get("tags") or {}
        town, town_hy = tag_name(tags)
        if town == "Unnamed":
            continue
        point = Point(node["lon"], node["lat"])
        point_metric = transform(TO_METRIC.transform, point)

        best_id, best_dist = None, float("inf")
        for fid, geom in river_metric.items():
            distance = point_metric.distance(geom)
            if distance < best_dist:
                best_dist, best_id = distance, fid
        if best_id is None or best_dist > STATION_MAX_DIST_M:
            continue

        # Snap onto the river, then convert the metric point back to WGS84.
        snapped_metric, _ = nearest_points(river_metric[best_id], point_metric)
        lon, lat = TO_WGS84.transform(snapped_metric.x, snapped_metric.y)

        river_name = best_id.split(":", 1)[1].replace("-", " ").title()
        label = f"{river_name} at {town}"
        if label in used_names:
            continue
        used_names.add(label)

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [round(lon, COORD_PRECISION),
                                                              round(lat, COORD_PRECISION)]},
                "properties": {
                    "id": f"station:{_slug(label)}",
                    "kind": "station",
                    "name": label,
                    "name_hy": None,
                    "source_id": "src-derived-stations",
                    "river_feature_id": best_id,
                    "settlement": town,
                    "settlement_hy": town_hy,
                    "distance_to_town_m": round(best_dist, 1),
                    "position_status": "derived",
                },
            }
        )

    print(f"  {len(features)} stations derived from {len(settlements)} settlements")
    return features


def _slug(text: str) -> str:
    out = []
    for ch in text.lower():
        if ch.isalnum() and ch.isascii():
            out.append(ch)
        elif out and out[-1] != "-":
            out.append("-")
    slug = "".join(out).strip("-")
    if not slug:
        # Name has no Latin characters at all (e.g. an Armenian-only label).
        # Fall back to a stable hash so the id is still unique and repeatable.
        slug = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return slug


def _unique(candidate: str, taken: set[str]) -> str:
    """Guarantee id uniqueness without breaking run-to-run reproducibility."""
    if candidate not in taken:
        taken.add(candidate)
        return candidate
    suffix = 2
    while f"{candidate}-{suffix}" in taken:
        suffix += 1
    unique = f"{candidate}-{suffix}"
    taken.add(unique)
    return unique


# --------------------------------------------------------------------------
# Simulated observations
# --------------------------------------------------------------------------
def build_observations(stations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Seeded synthetic discharge and water level for the derived stations.

    Shaped like an Armenian river regime — spring snowmelt peak, late-summer
    low flow — with a deliberate mix of full, gappy and entirely absent records
    so the missing-data behaviour is demonstrable.
    """
    print("\n[observations] simulated series (labelled simulated everywhere)")
    rng = np.random.default_rng(SEED_RNG)

    dates: list[date] = []
    cursor = OBS_START
    while cursor <= OBS_END:
        dates.append(cursor)
        cursor += timedelta(days=OBS_STEP_DAYS)

    rows: list[dict[str, Any]] = []
    n = len(stations)
    # Reproducible station roles: some have no data at all, some are gappy,
    # some are given a genuine multi-year decline for the trend question.
    no_data_idx = set(rng.choice(n, size=max(2, n // 10), replace=False).tolist())
    remaining = [i for i in range(n) if i not in no_data_idx]
    declining_idx = set(rng.choice(remaining, size=max(3, len(remaining) // 4), replace=False).tolist())
    gappy_idx = set(rng.choice(remaining, size=max(2, len(remaining) // 6), replace=False).tolist())

    for index, station in enumerate(stations):
        station_id = station["properties"]["id"]
        if index in no_data_idx:
            continue

        base_discharge = float(rng.uniform(1.2, 28.0))
        base_level = float(rng.uniform(0.5, 3.2))
        # Annual fraction of change, applied linearly across the record.
        drift = float(rng.uniform(-0.22, -0.06)) if index in declining_idx else float(rng.uniform(-0.03, 0.05))
        phase = float(rng.uniform(-0.25, 0.25))
        noise_scale = float(rng.uniform(0.05, 0.14))

        for step, day in enumerate(dates):
            years_elapsed = (day - OBS_START).days / 365.25
            doy = day.timetuple().tm_yday
            # Snowmelt peak around day 125 (early May).
            seasonal = 1.0 + 0.65 * math.sin(2 * math.pi * (doy - 125) / 365.25 + phase)
            trend = 1.0 + drift * years_elapsed

            if index in gappy_idx and (step // 8) % 5 == 3:
                discharge = None
                level = None
            else:
                wobble = 1.0 + float(rng.normal(0.0, noise_scale))
                discharge = max(0.02, base_discharge * seasonal * trend * wobble)
                level = max(0.02, base_level * (0.55 + 0.45 * seasonal) * trend
                            * (1.0 + float(rng.normal(0.0, noise_scale * 0.6))))

            stamp = day.isoformat()
            rows.append(
                {
                    "id": f"obs:{station_id}:discharge_m3s:{stamp}",
                    "feature_id": station_id,
                    "metric": "discharge_m3s",
                    "timestamp": stamp,
                    "value": "" if discharge is None else f"{discharge:.4f}",
                    "unit": "m3/s",
                    "source_id": "src-simulated-observations",
                    "status": "simulated",
                }
            )
            rows.append(
                {
                    "id": f"obs:{station_id}:water_level_m:{stamp}",
                    "feature_id": station_id,
                    "metric": "water_level_m",
                    "timestamp": stamp,
                    "value": "" if level is None else f"{level:.4f}",
                    "unit": "m",
                    "source_id": "src-simulated-observations",
                    "status": "simulated",
                }
            )

    print(f"  {len(rows):,} rows | {n - len(no_data_idx)} stations with data, "
          f"{len(no_data_idx)} without, {len(gappy_idx)} gappy, {len(declining_idx)} declining")
    return rows


# --------------------------------------------------------------------------
# Catalogues
# --------------------------------------------------------------------------
def build_sources() -> list[dict[str, Any]]:
    return [
        {
            "id": "src-geoboundaries-adm0",
            "name": "geoBoundaries ARM ADM0 (national boundary)",
            "organization": "geoBoundaries / William & Mary geoLab",
            "url": "https://www.geoboundaries.org/api/current/gbOpen/ARM/ADM0/",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "CC BY 4.0",
            "notes": "Open release of the Armenian national boundary.",
        },
        {
            "id": "src-geoboundaries-adm1",
            "name": "geoBoundaries ARM ADM1 (marz boundaries)",
            "organization": "geoBoundaries / William & Mary geoLab",
            "url": "https://www.geoboundaries.org/api/current/gbOpen/ARM/ADM1/",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "CC BY 4.0",
            "notes": "Provincial (marz) boundaries, including Yerevan.",
        },
        {
            "id": "src-osm-rivers",
            "name": "OpenStreetMap named rivers in Armenia",
            "organization": "OpenStreetMap contributors",
            "url": "https://overpass-api.de/api/interpreter",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "ODbL 1.0",
            "notes": (
                "Overpass query waterway=river with a name, inside the Armenian "
                "national area. Segments merged by name; geometry simplified to "
                "about 30 m for the demo snapshot."
            ),
        },
        {
            "id": "src-osm-waterbodies",
            "name": "OpenStreetMap lakes and reservoirs in Armenia",
            "organization": "OpenStreetMap contributors",
            "url": "https://overpass-api.de/api/interpreter",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "ODbL 1.0",
            "notes": (
                "Overpass query natural=water with water in {lake, reservoir, pond} "
                "or landuse=reservoir, with a name."
            ),
        },
        {
            "id": "src-derived-stations",
            "name": "Derived river observation points",
            "organization": "OpenWater Armenia (this project)",
            "url": "https://github.com/openwater-armenia/hackathon-mvp#derived-stations",
            "retrieved_at": RETRIEVED,
            "status": "derived",
            "license": "ODbL 1.0 (inherits OpenStreetMap geometry)",
            "notes": (
                "NOT an official gauge network. Positions are computed by snapping "
                "real OSM cities and towns onto the nearest real named river within "
                f"{STATION_MAX_DIST_M:.0f} m. Armenia's water monitoring network is "
                "operated by the Hydrometeorology and Monitoring Center SNCO under "
                "the Ministry of Environment, and is not published as open geodata; "
                "these points stand in for it so the spatial workflow can be shown."
            ),
        },
        {
            "id": "src-simulated-observations",
            "name": "Simulated discharge and water level series",
            "organization": "OpenWater Armenia (this project)",
            "url": "https://github.com/openwater-armenia/hackathon-mvp#simulated-observations",
            "retrieved_at": RETRIEVED,
            "status": "simulated",
            "license": "CC0 1.0",
            "notes": (
                "Entirely synthetic. Generated with a fixed seed from a seasonal "
                "snowmelt model plus noise and a per-station trend. Reproduces "
                "the shape of an Armenian river regime but carries NO information "
                "about real conditions. Never cite these values as measurements."
            ),
        },
    ]


def build_metrics() -> list[dict[str, Any]]:
    return [
        {
            "key": "discharge_m3s",
            "label": "River discharge",
            "unit": "m3/s",
            "description": "Volumetric flow rate at the observation point. Simulated.",
            "higher_is_better": None,
        },
        {
            "key": "water_level_m",
            "label": "Water level (stage)",
            "unit": "m",
            "description": "Water surface height above the local gauge datum. Simulated.",
            "higher_is_better": None,
        },
    ]


# --------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-observations", action="store_true")
    args = parser.parse_args()

    if not RAW.exists():
        raise SystemExit(f"Raw data not found at {RAW}. Run scripts/fetch_raw_data.py first.")

    SEED.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    print(f"raw  : {RAW}\nwork : {WORK}\nseed : {SEED}")

    admin = build_admin()
    write_geojson(SEED / "admin.geojson", admin)

    rivers, river_geoms = build_rivers()
    write_geojson(SEED / "rivers.geojson", rivers)

    lakes, reservoirs = build_waterbodies()
    write_geojson(SEED / "lakes.geojson", lakes)
    write_geojson(SEED / "reservoirs.geojson", reservoirs)

    stations = build_stations(river_geoms)
    write_geojson(SEED / "stations.geojson", stations)

    # Full-resolution river geometry stays on WEKA, out of the repository.
    write_geojson(
        WORK / "rivers_full_resolution.geojson",
        [
            {"type": "Feature", "geometry": mapping(geom), "properties": {"id": fid}}
            for fid, geom in sorted(river_geoms.items())
        ],
    )

    (SEED / "sources.json").write_text(
        json.dumps(build_sources(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (SEED / "metrics.json").write_text(
        json.dumps(build_metrics(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"\n  wrote data/seed/sources.json and data/seed/metrics.json")

    if not args.skip_observations:
        rows = build_observations(stations)
        obs_path = SEED / "observations.csv"
        with obs_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["id", "feature_id", "metric", "timestamp", "value", "unit",
                            "source_id", "status"],
            )
            writer.writeheader()
            writer.writerows(rows)
        print(f"  wrote data/seed/observations.csv ({obs_path.stat().st_size:,} bytes)")

    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
