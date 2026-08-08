#!/usr/bin/env python3
"""Turn the raw downloads into the small demo snapshots under data/seed/.

Reads   $OPENWATER_DATA_ROOT/raw   (written by scripts/fetch_raw_data.py)
Writes  $OPENWATER_DATA_ROOT/work  full-resolution intermediates
        data/seed/                 simplified, demo-ready snapshots (committed)

Provenance rules enforced here:
  * boundaries, rivers, lakes and reservoirs keep their real upstream source;
  * reaches carry HydroRIVERS' real discharge, catchment and network topology;
  * station locations are DERIVED (snapped to real rivers near real towns) and
    are labelled as such — OSM has no water-monitoring network for Armenia.

Observation time series are fetched separately by scripts/fetch_observations.py,
which needs network access; this script is offline and deterministic.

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


def build_reaches() -> list[dict[str, Any]]:
    """HydroRIVERS reaches clipped to Armenia.

    Unlike the OSM river layer, which is display geometry, each reach carries
    real hydrological attributes: long-term average discharge, upstream
    catchment area, Strahler order, and a NEXT_DOWN link to the reach it flows
    into. That last field is what makes upstream/downstream queries possible.
    """
    import geopandas as gpd

    print("\n[reaches] HydroRIVERS network clipped to Armenia")
    shp = RAW / "hydrorivers" / "HydroRIVERS_v10_eu_shp" / "HydroRIVERS_v10_eu.shp"
    if not shp.exists():
        print(f"  SKIPPED: {shp} not found — run scripts/fetch_raw_data.py")
        return []

    admin = json.loads((SEED / "admin.geojson").read_text())
    country = shape(
        next(f for f in admin["features"] if f["properties"]["admin_level"] == "country")["geometry"]
    )

    gdf = gpd.read_file(shp, bbox=country.bounds)
    gdf = gdf[gdf.intersects(country)]
    print(f"  {len(gdf)} reaches inside Armenia")

    features: list[dict[str, Any]] = []
    for _, row in gdf.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        simplified = geom.simplify(SIMPLIFY_RIVER, preserve_topology=True)
        features.append(
            {
                "type": "Feature",
                "geometry": round_geometry(simplified),
                "properties": {
                    "id": f"reach:{int(row.HYRIV_ID)}",
                    "kind": "reach",
                    "name": f"Reach {int(row.HYRIV_ID)}",
                    "name_hy": None,
                    "source_id": "src-hydrorivers",
                    # Topology. next_down_id is None at the network outlet.
                    "next_down_id": (f"reach:{int(row.NEXT_DOWN)}" if int(row.NEXT_DOWN) else None),
                    "main_river_id": int(row.MAIN_RIV),
                    # Real hydrological attributes.
                    "discharge_avg_m3s": round(float(row.DIS_AV_CMS), 4),
                    "catchment_km2": round(float(row.UPLAND_SKM), 2),
                    "stream_order": int(row.ORD_STRA),
                    "length_km": round(float(row.LENGTH_KM), 3),
                },
            }
        )

    orders = sorted({f["properties"]["stream_order"] for f in features})
    print(f"  Strahler orders present: {orders}")
    print(f"  discharge range: {min(f['properties']['discharge_avg_m3s'] for f in features):.3f}"
          f" – {max(f['properties']['discharge_avg_m3s'] for f in features):.1f} m3/s")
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
            "name": "Derived climate reference locations",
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
            "id": "src-hydrorivers",
            "name": "HydroRIVERS v1.0 (HydroSHEDS)",
            "organization": "World Wildlife Fund / McGill University",
            "url": "https://www.hydrosheds.org/products/hydrorivers",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "HydroSHEDS License (free for non-commercial and commercial use)",
            "notes": (
                "River network at 15 arc-second resolution. Long-term average "
                "discharge is modelled by WaterGAP, not gauged, so it describes "
                "typical conditions rather than any particular day. Also supplies "
                "upstream catchment area, Strahler order and the NEXT_DOWN links "
                "used for upstream/downstream queries."
            ),
        },
        {
            "id": "src-era5-precipitation",
            "name": "ERA5-Land daily precipitation via Open-Meteo",
            "organization": "ECMWF / Copernicus, served by Open-Meteo",
            "url": "https://open-meteo.com/en/docs/historical-weather-api",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "CC BY 4.0 (Copernicus), Open-Meteo API terms",
            "notes": (
                "Reanalysis, not a rain gauge: ERA5-Land assimilates observations "
                "into a physical model on a roughly 9 km grid. Real and defensible "
                "for regional totals, but it will not reproduce a specific gauge "
                "reading, and it smooths the extremes that matter in mountain terrain."
            ),
        },
        {
            "id": "src-glofas-discharge",
            "name": "GloFAS v4 daily river discharge via Open-Meteo",
            "organization": "ECMWF / Copernicus Emergency Management Service",
            "url": "https://open-meteo.com/en/docs/flood-api",
            "retrieved_at": RETRIEVED,
            "status": "secondary",
            "license": "CC BY 4.0 (Copernicus), Open-Meteo API terms",
            "notes": (
                "Modelled discharge on a 0.05 degree (~5 km) grid. That is coarse "
                "for Armenia's small mountain catchments, so this is attached ONLY "
                "to reaches where GloFAS agrees within a factor of 3 with "
                "HydroRIVERS' independent WaterGAP estimate. Reaches failing that "
                "check carry no daily series rather than a doubtful one."
            ),
        },
    ]


def build_metrics() -> list[dict[str, Any]]:
    return [
        {
            "key": "precipitation_mm",
            "label": "Daily precipitation",
            "unit": "mm",
            "description": (
                "ERA5-Land reanalysis precipitation at the climate reference "
                "location. Available for every climate reference location."
            ),
            "higher_is_better": None,
        },
        {
            "key": "discharge_m3s",
            "label": "River discharge (daily)",
            "unit": "m3/s",
            "description": (
                "GloFAS modelled daily flow, attached only to reaches where GloFAS "
                "and HydroRIVERS agree. Coverage is deliberately partial and may be "
                "absent entirely from a given snapshot — check the observation count "
                "before planning around it. Every reach separately carries a "
                "long-term average discharge as the feature attribute "
                "'discharge_avg_m3s', which is always available."
            ),
            "higher_is_better": None,
        },
    ]


# --------------------------------------------------------------------------
def main() -> int:
    argparse.ArgumentParser().parse_args()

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

    reaches = build_reaches()
    if reaches:
        write_geojson(SEED / "reaches.geojson", reaches)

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

    print("\nDone. Next: python scripts/fetch_observations.py "
          "(fetches the real time series; needs network access).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
