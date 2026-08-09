#!/usr/bin/env python3
"""Armenian settlements — cities, towns, villages and hamlets — from OpenStreetMap.

Source: https://overpass-api.de/api/interpreter, ODbL 1.0.

Why this exists. The project already queried Overpass for settlements, but with
the filter `place ~ ^(city|town)$`, because the only use was placing derived
observation points on rivers near towns. That filter silently excluded **988
villages and 32 hamlets** — about 95% of Armenia's inhabited places. Asked to
select Aygavan, a village in Ararat, the agent correctly reported that it had
no such feature, and the reason was a regex, not the absence of open data.

Villages are the unit most water questions are actually about: who is on the
network, whose river this is, which settlement sits below which reservoir. A
national map that only knows 48 cities and towns cannot answer them.

Each settlement is spatially joined to the marz containing it, so "villages in
Ararat" resolves without the agent guessing from names. Settlements that fall
outside every marz polygon are reported, not silently dropped.

    python scripts/fetch_settlements.py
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

from shapely.geometry import Point, shape
from shapely.strtree import STRtree

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

OVERPASS = "https://overpass-api.de/api/interpreter"
FALLBACK = "https://overpass.kumi.systems/api/interpreter"
SOURCE_ID = "src-osm-settlements"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

# Every inhabited place OSM records, not just the large ones.
QUERY = """
[out:json][timeout:300];
area["ISO3166-1"="AM"][admin_level=2]->.a;
(
  node["place"~"^(city|town|village|hamlet)$"]["name"](area.a);
);
out body;
"""

# Rough population bands, used only for map styling.
PLACE_RANK = {"city": 4, "town": 3, "village": 2, "hamlet": 1}


def fetch(force: bool = False) -> list[dict[str, Any]]:
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / "osm_settlements_all.json"
    if cached.exists() and not force:
        print(f"  cached  {cached.name}")
        return json.loads(cached.read_text(encoding="utf-8"))["elements"]

    payload = urllib.parse.urlencode({"data": QUERY}).encode()
    for endpoint in (OVERPASS, FALLBACK):
        try:
            print(f"  POST    {endpoint}")
            request = urllib.request.Request(endpoint, payload, {"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=400) as response:
                body = response.read()
            cached.write_bytes(body)
            print(f"  saved   {cached.name} ({len(body):,} bytes)")
            return json.loads(body.decode("utf-8"))["elements"]
        except Exception as exc:  # noqa: BLE001 - try the mirror before failing
            print(f"  ! {endpoint} failed: {exc}")
    raise SystemExit("Both Overpass endpoints failed.")


def slugify(text: str) -> str:
    out: list[str] = []
    for char in text.lower().strip():
        if char.isalnum() and char.isascii():
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")[:48]


def marz_index() -> tuple[STRtree, list[dict[str, Any]]]:
    admin = json.loads((SEED / "admin.geojson").read_text(encoding="utf-8"))
    marzes = [f for f in admin["features"] if f["properties"].get("admin_level") == "marz"]
    shapes = [shape(f["geometry"]) for f in marzes]
    return STRtree(shapes), marzes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    print(f"[settlements] {OVERPASS}")
    elements = fetch(args.force)
    print(f"  {len(elements)} settlement nodes")

    tree, marzes = marz_index()
    marz_shapes = [shape(f["geometry"]) for f in marzes]

    features: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    unplaced: list[str] = []
    seen: set[str] = set()

    for node in sorted(elements, key=lambda e: e["id"]):
        tags = node.get("tags") or {}
        name_hy = tags.get("name")
        name = tags.get("name:en") or name_hy
        if not name:
            continue
        place = tags.get("place", "village")
        lon, lat = float(node["lon"]), float(node["lat"])
        point = Point(lon, lat)

        parent = None
        for index in tree.query(point):
            if marz_shapes[index].contains(point):
                parent = marzes[index]["properties"]
                break
        if parent is None:
            unplaced.append(name)

        # OSM ids keep two same-named villages apart, which Armenia has.
        feature_id = f"settlement:{slugify(name)}:{node['id']}"
        if feature_id in seen:
            continue
        seen.add(feature_id)

        population = tags.get("population")
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "id": feature_id,
                "kind": "settlement",
                "name": name,
                "name_hy": name_hy if name_hy != name else None,
                "source_id": SOURCE_ID,
                "place": place,
                "place_rank": PLACE_RANK.get(place, 1),
                "population": int(population) if (population or "").isdigit() else None,
                "marz": parent["name"] if parent else None,
                "marz_feature_id": parent["id"] if parent else None,
                "osm_id": node["id"],
            },
        })
        counts[place] = counts.get(place, 0) + 1

    if unplaced:
        print(f"  ! {len(unplaced)} settlement(s) fell outside every marz polygon "
              f"(border precision): {', '.join(unplaced[:5])}"
              f"{'…' if len(unplaced) > 5 else ''}")
    if not features:
        raise SystemExit("No settlements parsed — check the Overpass response.")

    output = SEED / "settlements.geojson"
    output.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\n  {len(features)} settlements: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    by_marz: dict[str, int] = {}
    for feature in features:
        key = feature["properties"]["marz"] or "(outside)"
        by_marz[key] = by_marz.get(key, 0) + 1
    for marz, count in sorted(by_marz.items(), key=lambda kv: -kv[1]):
        print(f"    {marz:<16} {count:4d}")
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    source = {
        "id": SOURCE_ID,
        "name": "Armenian settlements (cities, towns, villages, hamlets) from OpenStreetMap",
        "organization": "OpenStreetMap contributors",
        "url": "https://overpass-api.de/api/interpreter",
        "retrieved_at": date.today().isoformat(),
        "status": "secondary",
        "license": "ODbL 1.0",
        "notes": (
            f"{len(features)} inhabited places: "
            + ", ".join(f"{v} {k}s" for k, v in sorted(counts.items()))
            + ". Positions are the OSM place node — a single point for the "
            "settlement, NOT its built-up boundary, so 'inside this village' "
            "means 'at this point'. Each is spatially joined to the marz "
            "polygon containing it, so a settlement can be resolved to its "
            "province without name matching. Names come from OSM's name:en "
            "where present and the Armenian name otherwise; a handful of "
            "places near the border fall outside every marz polygon because "
            "boundary and point come from different sources. Crowd-sourced: "
            "coverage of small hamlets is good but not guaranteed complete, "
            "and population tags are sparse."
        ),
    }
    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(source)
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} (status: secondary) in sources.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
