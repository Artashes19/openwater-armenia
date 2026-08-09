#!/usr/bin/env python3
"""Download raw public source data for the Armenia water map.

Writes everything under $OPENWATER_DATA_ROOT/raw (WEKA). Nothing here lands in
the repository; scripts/build_seed_data.py turns these downloads into the small
demo snapshots under data/seed/.

Uses only the standard library so it can run before the conda env exists.

    python scripts/fetch_raw_data.py [--force]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", "data")).expanduser()
RAW = DATA_ROOT / "raw"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# Named rivers in Armenia.
Q_RIVERS = """
[out:json][timeout:300];
area["ISO3166-1"="AM"][admin_level=2]->.a;
(
  way["waterway"="river"]["name"](area.a);
  relation["waterway"="river"]["name"](area.a);
);
out geom;
"""

# Named lakes and reservoirs in Armenia.
Q_WATERBODIES = """
[out:json][timeout:300];
area["ISO3166-1"="AM"][admin_level=2]->.a;
(
  way["natural"="water"]["water"~"^(lake|reservoir|pond)$"]["name"](area.a);
  relation["natural"="water"]["water"~"^(lake|reservoir|pond)$"]["name"](area.a);
  way["landuse"="reservoir"]["name"](area.a);
  relation["landuse"="reservoir"]["name"](area.a);
);
out geom;
"""

# Settlements. This is deliberately city|town only: it feeds the DERIVED
# observation points, which are meant to sit near sizeable places on rivers.
# The full settlement list, including the 988 villages this filter excludes,
# is fetched separately by scripts/fetch_settlements.py into its own layer.
Q_SETTLEMENTS = """
[out:json][timeout:180];
area["ISO3166-1"="AM"][admin_level=2]->.a;
(
  node["place"~"^(city|town)$"]["name"](area.a);
);
out body;
"""

# Any real monitoring infrastructure OSM happens to know about.
Q_MONITORING = """
[out:json][timeout:180];
area["ISO3166-1"="AM"][admin_level=2]->.a;
(
  node["man_made"="monitoring_station"](area.a);
  way["man_made"="monitoring_station"](area.a);
  node["man_made"="gauge"](area.a);
  node["monitoring:water_level"="yes"](area.a);
);
out center;
"""


def fetch_url(url: str, dest: Path, force: bool = False) -> Path:
    if dest.exists() and not force:
        print(f"  cached  {dest.name} ({dest.stat().st_size:,} bytes)")
        return dest
    print(f"  GET     {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "openwater-armenia-mvp/0.1"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        payload = resp.read()
    dest.write_bytes(payload)
    print(f"  saved   {dest.name} ({len(payload):,} bytes)")
    return dest


def fetch_overpass(query: str, dest: Path, force: bool = False) -> Path:
    if dest.exists() and not force:
        print(f"  cached  {dest.name} ({dest.stat().st_size:,} bytes)")
        return dest
    last_error: Exception | None = None
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(1, 4):
            try:
                print(f"  POST    {endpoint} -> {dest.name} (attempt {attempt})")
                data = urllib.parse.urlencode({"data": query}).encode()
                req = urllib.request.Request(
                    endpoint,
                    data=data,
                    headers={"User-Agent": "openwater-armenia-mvp/0.1"},
                )
                with urllib.request.urlopen(req, timeout=400) as resp:
                    payload = resp.read()
                parsed = json.loads(payload)
                n = len(parsed.get("elements", []))
                if n == 0:
                    raise RuntimeError("Overpass returned 0 elements")
                dest.write_bytes(payload)
                print(f"  saved   {dest.name} ({len(payload):,} bytes, {n:,} elements)")
                return dest
            except Exception as exc:  # noqa: BLE001 - retry across endpoints
                last_error = exc
                print(f"  retry   {type(exc).__name__}: {exc}")
                time.sleep(5 * attempt)
    raise RuntimeError(f"Overpass failed for {dest.name}: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-download cached files")
    args = parser.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    print(f"Raw data root: {RAW}")

    print("\n[1/3] geoBoundaries administrative boundaries")
    for level in ("ADM0", "ADM1"):
        meta_path = fetch_url(
            f"https://www.geoboundaries.org/api/current/gbOpen/ARM/{level}/",
            RAW / f"gb_{level.lower()}_meta.json",
            args.force,
        )
        meta = json.loads(meta_path.read_text())
        fetch_url(meta["gjDownloadURL"], RAW / f"gb_{level.lower()}.geojson", args.force)

    print("\n[2/3] OpenStreetMap hydrography (Overpass)")
    fetch_overpass(Q_RIVERS, RAW / "osm_rivers.json", args.force)
    fetch_overpass(Q_WATERBODIES, RAW / "osm_waterbodies.json", args.force)
    fetch_overpass(Q_SETTLEMENTS, RAW / "osm_settlements.json", args.force)

    print("\n[3/4] OpenStreetMap monitoring infrastructure (may be sparse)")
    try:
        fetch_overpass(Q_MONITORING, RAW / "osm_monitoring.json", args.force)
    except Exception as exc:  # noqa: BLE001
        print(f"  none found ({exc}); stations will be derived from river geometry")
        (RAW / "osm_monitoring.json").write_text(json.dumps({"elements": []}))

    print("\n[4/4] HydroSHEDS HydroRIVERS (real discharge, catchment, network topology)")
    fetch_hydrorivers(args.force)

    print("\nDone.")
    return 0


def fetch_hydrorivers(force: bool = False) -> None:
    """HydroRIVERS v1.0, Europe/Middle East tile — Armenia sits inside it.

    This is the only large download (65 MB zipped, ~250 MB extracted) and it is
    what gives every river reach a real long-term discharge, a real upstream
    catchment area, and the NEXT_DOWN links that make upstream/downstream
    queries possible.
    """
    archive = RAW / "HydroRIVERS_v10_eu_shp.zip"
    extracted = RAW / "hydrorivers"
    fetch_url(
        "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_eu_shp.zip",
        archive,
        force,
    )
    if extracted.exists() and not force:
        print(f"  cached  {extracted.name}/ already extracted")
        return
    print(f"  unzip   {archive.name}")
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(extracted)
    print(f"  saved   {extracted}/")


if __name__ == "__main__":
    sys.exit(main())
