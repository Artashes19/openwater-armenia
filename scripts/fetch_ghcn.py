#!/usr/bin/env python3
"""Real Armenian weather stations and their daily records, from NOAA GHCN-Daily.

Source: https://www.ncei.noaa.gov/pub/data/ghcn/daily/ — the Global Historical
Climatology Network, US public domain.

This is the answer to the project's oldest honesty problem. The 44 features in
the `stations` layer are *derived* positions: real towns snapped onto real
rivers, standing in for a gauge network Armenia does not publish. The 53
features this script writes into the `gauges` layer are **real stations at
their real coordinates**, with records reaching back to 1891.

They are kept in a separate layer, with a separate FeatureKind, precisely so
the two can never be confused. A `gauge` is a place someone took a reading. A
`station` is a place we decided to sample a model at.

What it yields, per active station:

  precipitation_mm     daily total (GHCN PRCP, tenths of mm -> mm)
  temperature_mean_c   daily mean (TAVG, tenths of degC -> degC)
  temperature_max_c    daily maximum (TMAX)
  temperature_min_c    daily minimum (TMIN)
  snow_depth_mm        snow depth on the ground (SNWD, already mm)

Temperature and snow depth are new metric classes for this project. Snow depth
matters a great deal in Armenian hydrology: most of the flow is snowmelt.

Two caveats the data itself forces, both surfaced in the source notes:

  1. 37 of the 53 stations stopped reporting between 1976 and 1992, when the
     Soviet observation network collapsed. They are still written as features
     (their history is real and useful) but carry `active: false`.
  2. Among the active ones, PRCP generally ends in 2024 while temperature runs
     to the present. So GHCN does not replace ERA5 for the current year; it
     gives a real, gauged baseline to compare ERA5 against.

    python scripts/fetch_ghcn.py [--start 2015-01-01]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any, Iterator

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw" / "ghcn"

BASE = "https://www.ncei.noaa.gov/pub/data/ghcn/daily"
STATIONS_URL = f"{BASE}/ghcnd-stations.txt"
INVENTORY_URL = f"{BASE}/ghcnd-inventory.txt"
STATION_URL = f"{BASE}/by_station/{{station_id}}.csv.gz"

SOURCE_ID = "src-ghcn-daily"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

# A station counts as active if any element reached this year or later.
ACTIVE_SINCE = 2023

# GHCN element -> (metric key, unit, scale applied to the raw integer).
# PRCP and the temperatures are stored in tenths; SNWD is already millimetres.
ELEMENTS: dict[str, tuple[str, str, float]] = {
    "PRCP": ("precipitation_mm", "mm", 0.1),
    "TAVG": ("temperature_mean_c", "degC", 0.1),
    "TMAX": ("temperature_max_c", "degC", 0.1),
    "TMIN": ("temperature_min_c", "degC", 0.1),
    "SNWD": ("snow_depth_mm", "mm", 1.0),
}

# GHCN quality-flag column. Any non-blank value means the record failed one of
# NOAA's quality checks, so it is dropped rather than carried with a caveat.
QFLAG_COLUMN = 5


def _get(url: str, cache_name: str, binary: bool = False) -> bytes:
    """Download with an on-disk cache under $OPENWATER_DATA_ROOT/raw/ghcn."""
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / cache_name
    if cached.exists():
        print(f"  cached  {cache_name}")
        return cached.read_bytes()
    print(f"  GET     {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    cached.write_bytes(payload)
    print(f"  saved   {cache_name} ({len(payload):,} bytes)")
    return payload


def slugify(text: str) -> str:
    out = []
    for char in text.lower().strip():
        if char.isalnum():
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-") or "station"


def read_stations() -> dict[str, dict[str, Any]]:
    """Fixed-width station list, filtered to Armenia (GHCN country code AM)."""
    text = _get(STATIONS_URL, "ghcnd-stations.txt").decode("utf-8", errors="replace")
    stations: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        if not line.startswith("AM"):
            continue
        stations[line[0:11]] = {
            "station_id": line[0:11],
            "lat": float(line[12:20]),
            "lon": float(line[21:30]),
            "elevation_m": float(line[31:37]),
            # Underscores stand in for spaces in the GHCN name field.
            "name": line[41:71].strip().replace("_", " ").title(),
        }
    return stations


def read_inventory(station_ids: set[str]) -> dict[str, dict[str, tuple[int, int]]]:
    """Per-station, per-element first and last year of record."""
    text = _get(INVENTORY_URL, "ghcnd-inventory.txt").decode("utf-8", errors="replace")
    inventory: dict[str, dict[str, tuple[int, int]]] = {}
    for line in text.splitlines():
        station_id = line[0:11]
        if station_id not in station_ids:
            continue
        element = line[31:35].strip()
        inventory.setdefault(station_id, {})[element] = (int(line[36:40]), int(line[41:45]))
    return inventory


def station_rows(station_id: str, start: str) -> Iterator[dict[str, Any]]:
    """Daily records for one station, from `start`, quality-screened."""
    payload = _get(
        STATION_URL.format(station_id=station_id), f"{station_id}.csv.gz", binary=True
    )
    stamp_floor = start.replace("-", "")
    with gzip.open(io.BytesIO(payload), "rt", encoding="utf-8", errors="replace") as handle:
        for record in csv.reader(handle):
            if len(record) <= QFLAG_COLUMN:
                continue
            stamp = record[1]
            if stamp < stamp_floor:
                continue
            element = record[2]
            mapping = ELEMENTS.get(element)
            if mapping is None:
                continue
            if record[QFLAG_COLUMN].strip():
                continue  # failed a NOAA quality check
            try:
                raw = float(record[3])
            except ValueError:
                continue
            metric, unit, scale = mapping
            yield {
                "feature_id": f"gauge:{slugify(station_id)}",
                "metric": metric,
                "timestamp": f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}",
                "value": f"{raw * scale:.4f}",
                "unit": unit,
                "source_id": SOURCE_ID,
                "status": "secondary",
            }


def build_source(active: int, total: int) -> dict[str, Any]:
    return {
        "id": SOURCE_ID,
        "name": "NOAA GHCN-Daily — Armenian meteorological stations",
        "organization": "NOAA National Centers for Environmental Information",
        "url": "https://www.ncei.noaa.gov/pub/data/ghcn/daily/",
        "retrieved_at": date.today().isoformat(),
        "status": "secondary",
        "license": "Public domain (US Government work)",
        "notes": (
            f"{total} real Armenian meteorological stations at their published "
            f"coordinates, of which {active} still report. These are GAUGED "
            "observations — someone took a reading — unlike the ERA5 series, "
            "which is a model sampled at a point, and unlike the `stations` "
            "layer, whose positions are derived. Records reach back to 1891. "
            "Two limits matter: 37 stations stopped between 1976 and 1992 when "
            "the Soviet network collapsed and carry active=false; and among the "
            "active ones precipitation generally ends in 2024 while temperature "
            "runs to the present, so this does not replace ERA5 for the current "
            "year. Records failing NOAA's quality flag are dropped, not carried."
        ),
    }


def build_metrics() -> list[dict[str, Any]]:
    return [
        {
            "key": "temperature_mean_c",
            "label": "Daily mean air temperature",
            "unit": "degC",
            "description": (
                "Gauged daily mean air temperature at a real meteorological "
                "station (GHCN TAVG). Measured, not modelled."
            ),
            "higher_is_better": None,
        },
        {
            "key": "temperature_max_c",
            "label": "Daily maximum air temperature",
            "unit": "degC",
            "description": "Gauged daily maximum air temperature (GHCN TMAX).",
            "higher_is_better": None,
        },
        {
            "key": "temperature_min_c",
            "label": "Daily minimum air temperature",
            "unit": "degC",
            "description": "Gauged daily minimum air temperature (GHCN TMIN).",
            "higher_is_better": None,
        },
        {
            "key": "snow_depth_mm",
            "label": "Snow depth on the ground",
            "unit": "mm",
            "description": (
                "Gauged depth of snow lying on the ground (GHCN SNWD). Armenian "
                "river flow is largely snowmelt, so the winter snowpack is a "
                "leading indicator of the following spring's water availability."
            ),
            "higher_is_better": None,
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2015-01-01", help="earliest observation date")
    args = parser.parse_args()

    print(f"[ghcn] {BASE}")
    stations = read_stations()
    inventory = read_inventory(set(stations))
    print(f"  {len(stations)} Armenian stations in the GHCN inventory")

    features: list[dict[str, Any]] = []
    active_ids: list[str] = []
    for station_id, station in sorted(stations.items()):
        elements = inventory.get(station_id, {})
        if not elements:
            print(f"  ! {station_id} has no inventory entry, skipped")
            continue
        first = min(f for f, _ in elements.values())
        last = max(t for _, t in elements.values())
        active = last >= ACTIVE_SINCE
        if active:
            active_ids.append(station_id)
        feature_id = f"gauge:{slugify(station_id)}"
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [station["lon"], station["lat"]]},
            "properties": {
                "id": feature_id,
                "kind": "gauge",
                "name": station["name"],
                "name_hy": None,
                "source_id": SOURCE_ID,
                "station_id": station_id,
                "elevation_m": station["elevation_m"],
                "first_year": first,
                "last_year": last,
                "active": active,
                "elements": sorted(elements),
                # Stated on the feature itself so a map click shows it too.
                "position_status": "official station coordinates",
            },
        })

    print(f"  {len(active_ids)} still reporting since {ACTIVE_SINCE}")

    gauges_path = SEED / "gauges.geojson"
    gauges_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  wrote {gauges_path.relative_to(REPO_ROOT)} ({len(features)} gauges)")

    rows: list[dict[str, Any]] = []
    for station_id in active_ids:
        before = len(rows)
        rows.extend(station_rows(station_id, args.start))
        print(f"    {station_id} {stations[station_id]['name']:<24} {len(rows) - before:6d} rows")

    if not rows:
        raise SystemExit(
            "No observations extracted. Check the GHCN by_station layout before "
            "trusting this — the fixed-width parsing is layout-sensitive."
        )

    output = SEED / "observations_ghcn.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, lineterminator="\n", fieldnames=[
            "feature_id", "metric", "timestamp", "value", "unit", "source_id", "status",
        ])
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["feature_id"], r["metric"], r["timestamp"])))

    by_metric: dict[str, int] = {}
    for row in rows:
        by_metric[row["metric"]] = by_metric.get(row["metric"], 0) + 1
    print(f"\n  extracted {len(rows):,} gauged rows since {args.start}:")
    for metric, count in sorted(by_metric.items()):
        print(f"    {metric:24s} {count:7,d}")
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(build_source(len(active_ids), len(features)))
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} (status: secondary) in sources.json")

    metrics_path = SEED / "metrics.json"
    metrics = json.loads(metrics_path.read_text()) if metrics_path.exists() else []
    new = build_metrics()
    keys = {m["key"] for m in new}
    metrics = [m for m in metrics if m["key"] not in keys] + new
    metrics_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {len(new)} metrics in metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
