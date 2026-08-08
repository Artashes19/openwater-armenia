#!/usr/bin/env python3
"""Armenian groundwater and hydrogeology, from the Sustainable Caucasus GeoNode.

Source: https://sustainable-caucasus.unepgrid.ch/geoserver/ows — an open WFS
run by UNEP/GRID-Geneva with REC Caucasus, catalogued on Open Data Armenia.
No API key, no registration.

This closes a gap the project has had since the start: **there was no
groundwater data of any kind.** Two layers are combined into one `groundwater`
map layer, distinguished by a `subtype` property:

  aquifer  204 polygons  — named hydrogeological units, from Hydrogeology
  zone      56 lines     — fault zones, mineral-water discharge zones and
                           aquifer boundaries, from Groundwater_zones

The distinction matters when reading an answer: an aquifer polygon is an area
where groundwater is held, while a zone line is a structural boundary or a
discharge feature. They are not the same thing and should not be counted
together.

No observations — this is spatial context only. It tells you *where*
groundwater is and what rock holds it, not how much there is or how it is
changing. Armenia does not publish an open groundwater-level series.

    python scripts/fetch_geonode.py
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

from shapely.geometry import mapping, shape

# Display simplification, in degrees. ~0.0005 deg is roughly 40 m at this
# latitude — finer than the map ever renders, and the same order as the ~30 m
# already applied to the OSM hydrography. The full-resolution GeoJSON stays in
# $OPENWATER_DATA_ROOT/raw; only the simplified snapshot goes in the repo.
# Without this the groundwater layer alone carried 105,000 vertices, enough to
# lose the browser's WebGL context on load.
SIMPLIFY_TOLERANCE = 0.0005

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

WFS = "https://sustainable-caucasus.unepgrid.ch/geoserver/ows"
SOURCE_ID = "src-unepgrid-hydrogeology"
SOURCE_YEREVAN = "src-yerevan-groundwater"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

# GeoNode layer -> (subtype, attribute holding the human-readable label).
LAYERS: list[tuple[str, str, str]] = [
    ("Hydrogeology", "aquifer", "Aquifer"),
    ("Groundwater_zones", "zone", "Descript"),
]


def fetch_layer(typename: str) -> dict[str, Any]:
    """GetFeature as GeoJSON in WGS84. Cached under $OPENWATER_DATA_ROOT/raw."""
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / f"geonode_{typename}.geojson"
    if cached.exists():
        print(f"  cached  {cached.name}")
        return json.loads(cached.read_text(encoding="utf-8"))

    query = urllib.parse.urlencode({
        "service": "WFS",
        "version": "1.0.0",
        "request": "GetFeature",
        "typename": f"geonode:{typename}",
        "outputFormat": "application/json",
        "srsName": "EPSG:4326",
    })
    url = f"{WFS}?{query}"
    print(f"  GET     geonode:{typename}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    cached.write_bytes(payload)
    print(f"  saved   {cached.name} ({len(payload):,} bytes)")
    return json.loads(payload.decode("utf-8"))


def fetch_yerevan_groundwater() -> list[dict[str, Any]]:
    """Yerevan's shallow-groundwater polygons, banded by depth.

    A different publisher and a different classification from the national
    hydrogeology, so it carries its own source id.
    """
    url = (
        "https://gis.yerevan.am/server/rest/services/Hosted/"
        "Ստորգետնյա_ջրեր/FeatureServer/16/query"
        "?where=1%3D1&outFields=*&outSR=4326&returnGeometry=true&f=geojson"
    )
    cached = RAW / "yerevan_groundwater.geojson"
    if cached.exists():
        print(f"  cached  {cached.name}")
        payload = cached.read_bytes()
    else:
        print("  GET     yerevan Ստորգետնյա_ջրեր (shallow groundwater)")
        request = urllib.request.Request(
            urllib.parse.quote(url, safe=":/?&=%,"), headers={"User-Agent": USER_AGENT}
        )
        with urllib.request.urlopen(request, timeout=300) as response:
            payload = response.read()
        cached.write_bytes(payload)
        print(f"  saved   {cached.name} ({len(payload):,} bytes)")

    collection = json.loads(payload.decode("utf-8"))
    out: list[dict[str, Any]] = []
    for raw in collection.get("features", []):
        geometry = raw.get("geometry")
        if not geometry or not geometry.get("coordinates"):
            continue
        out.append({"geometry": geometry, "depth": (raw.get("properties") or {}).get("layer")})
    print(f"    yerevan shallow groundwater  {len(out)} features")
    return out


def simplify(geometry: dict[str, Any]) -> dict[str, Any] | None:
    """Reduce vertices for display, keeping the shape valid and non-empty.

    Falls back to the original geometry rather than dropping a feature: an
    over-simplified polygon that collapses is worse than a detailed one.
    """
    try:
        geom = shape(geometry)
    except Exception:  # noqa: BLE001 - a malformed geometry is reported, not fatal
        return geometry
    if geom.is_empty:
        return None
    simplified = geom.simplify(SIMPLIFY_TOLERANCE, preserve_topology=True)
    if simplified.is_empty or not simplified.is_valid:
        return geometry
    return mapping(simplified)


def slugify(text: str) -> str:
    out = []
    for char in text.lower().strip():
        if char.isalnum():
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")[:60] or "unnamed"


def main() -> int:
    argparse.ArgumentParser().parse_args()

    print(f"[geonode] {WFS}")
    features: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    skipped = 0

    for typename, subtype, label_field in LAYERS:
        collection = fetch_layer(typename)
        raw_features = collection.get("features", [])
        print(f"    geonode:{typename:<20} {len(raw_features)} features")
        for index, raw in enumerate(raw_features, start=1):
            geometry = raw.get("geometry")
            if not geometry or not geometry.get("coordinates"):
                skipped += 1
                continue
            geometry = simplify(geometry)
            if geometry is None:
                skipped += 1
                continue
            props = raw.get("properties") or {}
            label = str(props.get(label_field) or "").strip()
            if not label:
                label = f"Unnamed {subtype}"
            # Labels repeat across many polygons of the same unit, so the index
            # keeps ids unique without inventing a distinction that is not there.
            feature_id = f"groundwater:{subtype}:{slugify(label)}:{index}"
            features.append({
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "id": feature_id,
                    "kind": "groundwater",
                    "name": label,
                    "name_hy": None,
                    "source_id": SOURCE_ID,
                    "subtype": subtype,
                    "area_m2": props.get("Area"),
                    "geonode_layer": typename,
                },
            })
            counts[subtype] = counts.get(subtype, 0) + 1

    # Yerevan's own shallow-groundwater mapping, from the municipal GIS. It is
    # classified by depth band rather than by rock, so it answers a different
    # question from the national aquifer map and belongs in the same layer.
    yerevan = fetch_yerevan_groundwater()
    for index, raw in enumerate(yerevan, start=1):
        geometry = simplify(raw["geometry"])
        if geometry is None:
            skipped += 1
            continue
        depth = str(raw["depth"] or "").strip() or "unspecified depth"
        features.append({
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "id": f"groundwater:yerevan-shallow:{index}",
                "kind": "groundwater",
                "name": f"Yerevan shallow groundwater, {depth}",
                "name_hy": depth if not depth.isascii() else None,
                "source_id": SOURCE_YEREVAN,
                "subtype": "shallow_zone",
                "depth_band_hy": raw["depth"],
                "geonode_layer": None,
            },
        })
        counts["shallow_zone"] = counts.get("shallow_zone", 0) + 1

    if skipped:
        print(f"  ! {skipped} feature(s) had no geometry and were skipped")
    if not features:
        raise SystemExit("No features fetched — check the WFS typenames.")

    output = SEED / "groundwater.geojson"
    output.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\n  {len(features)} groundwater features: " +
          ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    source = {
        "id": SOURCE_ID,
        "name": "Armenian hydrogeology and groundwater zones (Sustainable Caucasus GeoNode)",
        "organization": "UNEP/GRID-Geneva with REC Caucasus",
        "url": "https://data.opendata.am/dataset/sustc-103",
        "retrieved_at": date.today().isoformat(),
        "status": "secondary",
        "license": "See per-layer GeoNode metadata; no blanket licence is published",
        "notes": (
            f"{counts.get('aquifer', 0)} hydrogeological unit polygons named by "
            f"the rock that holds the water, and {counts.get('zone', 0)} zone "
            "lines covering fault zones, mineral-water discharge zones and "
            "aquifer boundaries. Distinguish them by the subtype property: an "
            "aquifer polygon is an area holding groundwater, a zone line is a "
            "structural boundary or discharge feature, and they must not be "
            "counted together. This is spatial context only — it says where "
            "groundwater is and what rock holds it, NOT how much there is or "
            "whether it is declining. No groundwater level or abstraction "
            "series is published openly for Armenia. Undated: the source gives "
            "no survey date, so treat it as a static map, not a current state."
        ),
    }
    yerevan_source = {
        "id": SOURCE_YEREVAN,
        "name": "Yerevan shallow groundwater depth zones",
        "organization": "Yerevan Municipality",
        "url": "https://gis.yerevan.am/server/rest/services",
        "retrieved_at": date.today().isoformat(),
        "status": "official",
        "license": "NONE PUBLISHED — the portal is access:public but states no terms of reuse",
        "notes": (
            f"{counts.get('shallow_zone', 0)} polygons mapping shallow "
            "groundwater beneath Yerevan, banded by depth (for example the "
            "0-2 m band). Classified by depth rather than by rock, so it "
            "answers a different question from the national aquifer map and "
            "the two should not be merged into one count. Undated, and part "
            "of the city general plan rather than a monitoring product: it "
            "shows where shallow groundwater was mapped, not its level now."
        ),
    }
    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] not in {SOURCE_ID, SOURCE_YEREVAN}]
    sources.append(source)
    sources.append(yerevan_source)
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} (secondary) and {SOURCE_YEREVAN} (official)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
