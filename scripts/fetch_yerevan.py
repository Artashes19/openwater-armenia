#!/usr/bin/env python3
"""Yerevan's water infrastructure and city districts, from the municipality's GIS.

Sources, both open and queryable without a token:

  https://gis.yerevan.am/server/rest/services   Yerevan Municipality ArcGIS
                                                Enterprise. access: public.
  https://services5.arcgis.com/YuPcTyx6LZzHYYCO Acopian Center for the
                                                Environment, AUA — the public
                                                drinking-fountain survey.

This is the project's first city-scale data. Everything before it was national
or marz level, so questions about Yerevan could only be answered by clipping a
national layer to a bounding box.

Two map layers come out:

  utilities   water mains and conduits, sewerage, storm drains, irrigation
              sources, water lands, and 893 public drinking fountains
  districts   Yerevan's 12 administrative districts

The sewerage sub-layers are the most interesting thing here. The municipality
distinguishes areas that are sewered and connected to the city network, sewered
but NOT connected, and not sewered at all — a service-gap dataset, not just an
asset map.

**Two limits are recorded on the source and must stay visible.** First, these
are general-plan schematic outlines, not a live asset register: 36 water-supply
items do not describe every pipe in Yerevan. Second, the municipality publishes
no licence or terms anywhere on the portal, so reuse is not formally granted.

    python scripts/fetch_yerevan.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

from shapely.geometry import Polygon, mapping, shape

# Display simplification in degrees; ~0.00015 deg is roughly 12 m. Tighter than
# the national layers because these are city-scale features where 40 m would
# visibly distort a street-following pipe. The municipality's district polygons
# alone carried 1,180 vertices each at full resolution.
SIMPLIFY_TOLERANCE = 0.00015

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

CITY = "https://gis.yerevan.am/server/rest/services"
AUA = "https://services5.arcgis.com/YuPcTyx6LZzHYYCO/arcgis/rest/services"

SOURCE_CITY = "src-yerevan-gis"
SOURCE_AUA = "src-aua-fountains"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

# (service path, layer id, subtype, English label). Layer ids come from each
# service's FeatureServer root; they are not always 0.
UTILITY_LAYERS: list[tuple[str, int, str, str]] = [
    ("Hosted/Ջրամատակարարման_ցանցի_ուրվագիծ", 1, "water_source", "Water source, pumping station or reservoir"),
    ("Hosted/Ջրամատակարարման_ցանցի_ուրվագիծ", 2, "water_main", "Internal water supply network"),
    ("Hosted/Ջրամատակարարման_ցանցի_ուրվագիծ", 3, "water_conduit", "Conduit feeding the city"),
    ("Hosted/Կոյուղու_ցանցի_ուրվագիծ", 1, "sewer", "Sewerage network"),
    ("Hosted/Կոյուղու_ցանցի_ուրվագիծ", 2, "sewer_connected", "Sewered and connected to the city network"),
    ("Hosted/Կոյուղու_ցանցի_ուրվագիծ", 3, "unsewered_area", "Area with no sewerage"),
    ("Hosted/Կոյուղու_ցանցի_ուրվագիծ", 4, "sewer_unconnected", "Sewered but not connected to the city network"),
    ("Hosted/Հեղեղատար_կոյուղու_ցանցի_ուրվագիծ", 0, "storm_drain", "Storm sewer network"),
    ("Hosted/Ոռոգման_ջրի_հիմնական_աղբյուր", 0, "irrigation_source", "Main irrigation water source"),
    ("Hosted/Ջրային_հողեր", 22, "water_land", "Water land"),
    ("Hosted/Հրազդանի_կիրճ__Հատուկ_պահպանման_տարածք_", 4, "protected_gorge", "Hrazdan gorge special protection area"),
]

# Attributes worth keeping, mapped to readable keys.
ATTRIBUTE_ALIASES = {
    "anun": "label_hy",
    "անվանում": "label_hy",
    "անվանում_1": "label_hy",
    "paym_nshan": "label_hy",
    "Տրամագիծ": "pipe_diameter",
    "հասցե": "address_hy",
    "տեսակ": "works_type_hy",
    "երկար": "length_m",
    "community": "district_hy",
    "layer": "source_layer",
}


def _get_json(url: str, cache_name: str) -> dict[str, Any]:
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / cache_name
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    safe = urllib.parse.quote(url, safe=":/?&=%,")
    request = urllib.request.Request(safe, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    cached.write_bytes(payload)
    return json.loads(payload.decode("utf-8"))


def _signed_area(ring: list[list[float]]) -> float:
    total = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        total += x1 * y2 - x2 * y1
    return total / 2.0


def esri_to_geojson(geometry: dict[str, Any], geometry_type: str) -> dict[str, Any] | None:
    """Convert one Esri geometry to GeoJSON.

    Rings need real work. Esri winds exterior rings clockwise and holes
    counter-clockwise in one flat list, so treating every ring as its own
    polygon would double-count any area that has a hole in it. Rings are
    separated by sign and each hole is attached to the exterior containing it.
    """
    if not geometry:
        return None

    if geometry_type == "esriGeometryPoint":
        x, y = geometry.get("x"), geometry.get("y")
        if x is None or y is None:
            return None
        return {"type": "Point", "coordinates": [x, y]}

    if geometry_type == "esriGeometryPolyline":
        paths = [p for p in geometry.get("paths", []) if len(p) >= 2]
        if not paths:
            return None
        if len(paths) == 1:
            return {"type": "LineString", "coordinates": paths[0]}
        return {"type": "MultiLineString", "coordinates": paths}

    if geometry_type == "esriGeometryPolygon":
        rings = [r for r in geometry.get("rings", []) if len(r) >= 4]
        if not rings:
            return None
        outers = [r for r in rings if _signed_area(r) < 0]
        holes = [r for r in rings if _signed_area(r) >= 0]
        # A ring set that is all one direction has no holes to attach.
        if not outers:
            outers, holes = holes, []

        shells = [Polygon(r) for r in outers]
        assigned: list[list[list[list[float]]]] = [[] for _ in outers]
        for hole in holes:
            point = Polygon(hole).representative_point()
            for index, shell in enumerate(shells):
                if shell.covers(point):
                    assigned[index].append(hole)
                    break
            # A hole matching no shell is dropped: keeping it as its own
            # polygon would invent area that the source does not claim.

        polygons = [
            mapping(Polygon(outer, inner))["coordinates"]
            for outer, inner in zip(outers, assigned)
        ]
        if len(polygons) == 1:
            return {"type": "Polygon", "coordinates": polygons[0]}
        return {"type": "MultiPolygon", "coordinates": polygons}

    return None


def simplify(geometry: dict[str, Any] | None) -> dict[str, Any] | None:
    """Reduce vertices for display, never at the cost of a valid shape."""
    if geometry is None:
        return None
    try:
        geom = shape(geometry)
    except Exception:  # noqa: BLE001 - malformed geometry is dropped by the caller
        return geometry
    if geom.is_empty:
        return None
    reduced = geom.simplify(SIMPLIFY_TOLERANCE, preserve_topology=True)
    if reduced.is_empty or not reduced.is_valid:
        return geometry
    return mapping(reduced)


def slugify(text: str) -> str:
    out = []
    for char in str(text).lower().strip():
        if char.isalnum() and char.isascii():
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")[:50]


def fetch_city_layer(path: str, layer_id: int) -> tuple[list[dict[str, Any]], str]:
    url = (
        f"{CITY}/{path}/FeatureServer/{layer_id}/query"
        "?where=1%3D1&outFields=*&outSR=4326&returnGeometry=true&f=json"
    )
    # Service paths are Armenian, so an ASCII slug collapses them all to the
    # same string and the cache silently serves one layer's data for another.
    # Hash the full path instead.
    digest = hashlib.sha1(path.encode("utf-8")).hexdigest()[:10]
    cache = f"yerevan_{digest}_{layer_id}.json"
    payload = _get_json(url, cache)
    if "error" in payload:
        raise SystemExit(f"{path}/{layer_id}: {payload['error']}")
    return payload.get("features", []), payload.get("geometryType", "")


def main() -> int:
    argparse.ArgumentParser().parse_args()
    print(f"[yerevan] {CITY}")

    utilities: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    dropped = 0

    for path, layer_id, subtype, label in UTILITY_LAYERS:
        records, geometry_type = fetch_city_layer(path, layer_id)
        kept = 0
        for index, record in enumerate(records, start=1):
            geometry = simplify(esri_to_geojson(record.get("geometry") or {}, geometry_type))
            if geometry is None:
                dropped += 1
                continue
            attributes = record.get("attributes") or {}
            extra = {
                ATTRIBUTE_ALIASES[key]: value
                for key, value in attributes.items()
                if key in ATTRIBUTE_ALIASES and value not in (None, "")
            }
            name = str(extra.get("label_hy") or extra.get("address_hy") or label)
            utilities.append({
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "id": f"utility:{subtype}:{index}",
                    "kind": "utility",
                    "name": name if name.isascii() else label,
                    "name_hy": name if not name.isascii() else None,
                    "source_id": SOURCE_CITY,
                    "subtype": subtype,
                    "subtype_label": label,
                    **extra,
                },
            })
            kept += 1
        counts[subtype] = kept
        print(f"    {subtype:<20} {kept:5d}  ({geometry_type})")

    # Public drinking fountains — a different publisher, so a different source id.
    print(f"  {AUA}")
    fountains = _get_json(
        f"{AUA}/Fountains/FeatureServer/0/query"
        "?where=1%3D1&outFields=Name,Lon,Lat,Altitude&outSR=4326&f=geojson",
        "aua_fountains.geojson",
    )
    fountain_count = 0
    for index, raw in enumerate(fountains.get("features", []), start=1):
        geometry = raw.get("geometry")
        if not geometry or not geometry.get("coordinates"):
            dropped += 1
            continue
        props = raw.get("properties") or {}
        utilities.append({
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "id": f"utility:fountain:{index}",
                "kind": "utility",
                "name": f"Public drinking fountain {index}",
                "name_hy": None,
                "source_id": SOURCE_AUA,
                "subtype": "fountain",
                "subtype_label": "Public drinking fountain (pulpulak)",
                "altitude_m": props.get("Altitude"),
            },
        })
        fountain_count += 1
    counts["fountain"] = fountain_count
    print(f"    {'fountain':<20} {fountain_count:5d}  (Point)")

    if dropped:
        print(f"  ! {dropped} feature(s) had unusable geometry and were dropped")

    utilities_path = SEED / "utilities.geojson"
    utilities_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": utilities}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  wrote {utilities_path.relative_to(REPO_ROOT)} ({len(utilities)} features)")

    # Districts — Yerevan's 12 administrative units.
    records, geometry_type = fetch_city_layer("Hosted/Yerevan_Districts", 0)
    districts: list[dict[str, Any]] = []
    for record in records:
        geometry = simplify(esri_to_geojson(record.get("geometry") or {}, geometry_type))
        if geometry is None:
            continue
        attributes = record.get("attributes") or {}
        name_hy = str(attributes.get("settlement_name") or "").strip()
        code = str(attributes.get("community_code") or "").strip()
        districts.append({
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "id": f"district:yerevan:{code or slugify(name_hy)}",
                "kind": "district",
                "name": name_hy,
                "name_hy": name_hy,
                "source_id": SOURCE_CITY,
                "community_code": code,
                "settlement_type_hy": attributes.get("settlement_type"),
                "parent_admin_id": "admin:adm1:yerevan",
            },
        })
    districts_path = SEED / "districts.geojson"
    districts_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": districts}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  wrote {districts_path.relative_to(REPO_ROOT)} ({len(districts)} districts)")

    sources = [
        {
            "id": SOURCE_CITY,
            "name": "Yerevan Municipality GIS — water supply, sewerage and districts",
            "organization": "Yerevan Municipality",
            "url": "https://gis.yerevan.am/server/rest/services",
            "retrieved_at": date.today().isoformat(),
            "status": "official",
            "license": "NONE PUBLISHED — the portal is access:public but states no terms of reuse",
            "notes": (
                "Yerevan Municipality's own ArcGIS Enterprise server, public and "
                "queryable without a token. Covers the water supply network "
                "(sources, pumping stations, named reservoirs with capacity, "
                "internal network and city-feeding conduits), sewerage, storm "
                "drains, irrigation sources, water lands and the 12 city "
                "districts. The sewerage layers separate areas that are sewered "
                "AND connected to the city network, sewered but NOT connected, "
                "and not sewered at all — a service-gap record. TWO LIMITS: "
                "these are general-plan schematic outlines, NOT a live asset "
                "register, so 36 water-supply items do not describe every pipe "
                "in Yerevan and counts must not be read as an inventory; and "
                "the municipality publishes no licence or terms, so reuse is "
                "not formally granted. Undated — no survey date is given."
            ),
        },
        {
            "id": SOURCE_AUA,
            "name": "Yerevan public drinking fountains (pulpulaks)",
            "organization": "Acopian Center for the Environment, American University of Armenia",
            "url": "https://services5.arcgis.com/YuPcTyx6LZzHYYCO/arcgis/rest/services/Fountains/FeatureServer/0",
            "retrieved_at": date.today().isoformat(),
            "status": "secondary",
            "license": "Not stated by the publisher",
            "notes": (
                f"{fountain_count} public drinking fountains surveyed across "
                "Yerevan, with position and altitude. A university survey, not "
                "a municipal asset register, and undated — a fountain in this "
                "layer may since have been removed or may be out of service. "
                "Coverage is the surveyed area, which is not guaranteed to be "
                "the whole city."
            ),
        },
    ]
    sources_path = SEED / "sources.json"
    existing = json.loads(sources_path.read_text()) if sources_path.exists() else []
    new_ids = {s["id"] for s in sources}
    existing = [s for s in existing if s["id"] not in new_ids] + sources
    sources_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_CITY} (official) and {SOURCE_AUA} (secondary)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
