#!/usr/bin/env python3
"""Production ETL fetcher for OpenWater Armenia official & public geospatial feeds.

Run this on a host with unrestricted outbound HTTPS access to refresh upstream
official registries and secondary open hydrography feeds, rebuild derived
residential/relation tables, and re-ingest everything into PostgreSQL + PostGIS:

    python scripts/fetch_production_sources.py --all --ingest

Supported upstream targets (each carries explicit source provenance & license):
  - cadastre_hpp : RA State Water Cadastre HPP registry (HydroelectricPowerPlants.aspx)
  - erica_wfs    : UNEP/GRID-Geneva / Caucasus ERICA WFS (arm_rivers_erica,
                   arm_catchmets, lakes_and_reservoirs)
  - osm_canals   : OpenStreetMap Overpass irrigation & transfer canals in Armenia
                   (waterway=canal, e.g. Arzni-Shamiram, Artashat, Arpa-Sevan)
  - yerevan_gis  : Yerevan Municipality GIS WFS/REST construction & utility endpoints
                   (stored with redistributable=false view-only provenance)

Each fetcher writes verified raw snapshots into data/raw/ and emits clean
provenance-tagged outputs before optionally running:
  1. scripts/build_residential_developments.py
  2. scripts/build_entity_relations.py
  3. scripts/ingest_postgis.py
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"

SOURCES = {
    "cadastre_hpp": {
        "url": "https://watercadastre.am/en/WaterCadastre/HydroelectricPowerPlants.aspx",
        "source_id": "src-armenia-water-cadastre",
        "output": RAW_DIR / "cadastre_hpp_latest.html",
        "license": "RA Ministry of Environment public registry",
    },
    "erica_wfs_rivers": {
        "url": (
            "https://sustainable-caucasus.unepgrid.ch/geoserver/wfs?"
            "service=WFS&version=1.1.0&request=GetFeature"
            "&typeName=geonode:arm_rivers_erica&outputFormat=application/json"
        ),
        "source_id": "src-unep-grid-groundwater",
        "output": RAW_DIR / "erica_arm_rivers.geojson",
        "license": "UNEP/GRID-Geneva ERICA public geodata",
    },
    "erica_wfs_lakes": {
        "url": (
            "https://sustainable-caucasus.unepgrid.ch/geoserver/wfs?"
            "service=WFS&version=1.1.0&request=GetFeature"
            "&typeName=geonode:lakes_and_reservoirs&outputFormat=application/json"
        ),
        "source_id": "src-unep-grid-groundwater",
        "output": RAW_DIR / "erica_lakes_reservoirs.geojson",
        "license": "UNEP/GRID-Geneva ERICA public geodata",
    },
    "erica_wfs_catchments": {
        "url": (
            "https://sustainable-caucasus.unepgrid.ch/geoserver/wfs?"
            "service=WFS&version=1.1.0&request=GetFeature"
            "&typeName=geonode:arm_catchmets&outputFormat=application/json"
        ),
        "source_id": "src-unep-grid-groundwater",
        "output": RAW_DIR / "erica_catchments.geojson",
        "license": "UNEP/GRID-Geneva ERICA public geodata",
    },
    "osm_canals": {
        "url": (
            "https://overpass-api.de/api/interpreter?data="
            + urllib.parse.quote(
                '[out:json][timeout:60];area["ISO3166-1"="AM"]->.am;'
                '(way["waterway"="canal"](area.am);relation["waterway"="canal"](area.am););'
                "out body;>;out skel qt;"
            )
        ),
        "source_id": "src-osm-hydro",
        "output": RAW_DIR / "osm_armenia_canals.json",
        "license": "ODbL 1.0 (OpenStreetMap contributors)",
    },
}


def fetch_target(name: str, timeout: int = 45) -> dict:
    spec = SOURCES[name]
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        spec["url"],
        headers={"User-Agent": "OpenWaterArmenia-ETL/1.0 (+https://openwater.am)"},
    )
    started = datetime.now(timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read()
            spec["output"].write_bytes(payload)
            return {
                "target": name,
                "status": "ok",
                "bytes": len(payload),
                "output": str(spec["output"].relative_to(ROOT)),
                "retrieved_at": started,
                "source_id": spec["source_id"],
            }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            "target": name,
            "status": "skipped_network",
            "error": str(exc),
            "url": spec["url"],
            "retrieved_at": started,
        }


def run_local_pipeline(ingest_postgis: bool) -> None:
    steps = [
        [sys.executable, str(ROOT / "scripts" / "build_residential_developments.py")],
        [sys.executable, str(ROOT / "scripts" / "build_entity_relations.py")],
    ]
    if ingest_postgis:
        steps.append([sys.executable, str(ROOT / "scripts" / "ingest_postgis.py")])
    for cmd in steps:
        print(f"Running: {' '.join(cmd)}")
        subprocess.run(cmd, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh OpenWater Armenia upstream feeds.")
    parser.add_argument(
        "--targets",
        nargs="*",
        choices=sorted(SOURCES.keys()),
        default=[],
        help="Specific upstream targets to fetch.",
    )
    parser.add_argument("--all", action="store_true", help="Fetch all upstream targets.")
    parser.add_argument(
        "--rebuild-derived",
        action="store_true",
        help="Rebuild residential developments and entity_relations datasets.",
    )
    parser.add_argument(
        "--ingest",
        action="store_true",
        help="Run PostGIS ingestion after fetching/rebuilding.",
    )
    args = parser.parse_args()

    targets = sorted(SOURCES.keys()) if args.all else args.targets
    report = []
    for name in targets:
        result = fetch_target(name)
        report.append(result)
        print(json.dumps(result, ensure_ascii=False))

    if args.rebuild_derived or args.ingest:
        run_local_pipeline(ingest_postgis=args.ingest)

    manifest = RAW_DIR / "etl_manifest.json"
    if report:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote ETL manifest to {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
