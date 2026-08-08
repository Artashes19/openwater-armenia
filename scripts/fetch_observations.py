#!/usr/bin/env python3
"""Fetch the real observation time series into data/seed/observations.csv.

Two series, both real, both reanalysis rather than gauge readings:

  precipitation_mm  ERA5-Land daily precipitation at every observation point.
                    Precipitation is a continuous field, so sampling it at a
                    point is meaningful everywhere.

  discharge_m3s     GloFAS daily river discharge, attached ONLY to reaches
                    where GloFAS agrees within AGREEMENT_FACTOR of HydroRIVERS'
                    independent WaterGAP estimate. GloFAS runs on a ~5 km grid,
                    which does not resolve most Armenian rivers; without this
                    check a small stream silently inherits a neighbouring large
                    river's flow. Reaches that fail carry no series at all.

Needs network access. Run after scripts/build_seed_data.py.

    python scripts/fetch_observations.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"

START_DATE = "2023-01-01"
END_DATE = "2025-12-31"

# The validity probe only needs to compare orders of magnitude, so it uses one
# season rather than the full record. That is ~12x less data than the series
# fetch, which matters: Open-Meteo rate-limits by volume, per hour.
PROBE_START = "2024-03-01"
PROBE_END = "2024-06-30"

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"

# Reach selection for the discharge series.
MIN_CATCHMENT_KM2 = 300.0   # below this GloFAS has no meaningful channel
AGREEMENT_FACTOR = 3.0      # GloFAS must be within this factor of HydroRIVERS
MAX_REACHES = 30            # keeps the committed CSV to a sensible size
MIN_SEPARATION_KM = 12.0    # so the selection is not one river sampled repeatedly

BATCH = 40
SLEEP_S = 8

# Intermediates live on the data root so a rate-limited run can be resumed
# without repaying for the parts that already succeeded.
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
CACHE = DATA_ROOT / "work"


def cache_path(name: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE / name


def load_cache(name: str) -> Any | None:
    path = cache_path(name)
    if not path.exists():
        return None
    print(f"  reusing cached {path.name}")
    return json.loads(path.read_text())


def save_cache(name: str, payload: Any) -> None:
    cache_path(name).write_text(json.dumps(payload), encoding="utf-8")


def request(url: str, params: dict[str, str]) -> list[dict[str, Any]]:
    """GET with backoff. Open-Meteo rate-limits by data volume, not call count."""
    full = f"{url}?{urllib.parse.urlencode(params)}"
    for attempt in range(6):
        try:
            with urllib.request.urlopen(full, timeout=300) as response:
                payload = json.loads(response.read())
            return payload if isinstance(payload, list) else [payload]
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                raise
            wait = 20 * (attempt + 1)
            print(f"    rate limited, waiting {wait}s", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"still rate limited after 6 attempts: {url}")


def batched(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def fetch_series(
    url: str,
    daily_variable: str,
    points: list[tuple[float, float]],
    start: str = START_DATE,
    end: str = END_DATE,
) -> list[tuple[list[str], list[float | None]]]:
    """Return (dates, values) per point, in the order the points were given."""
    out: list[tuple[list[str], list[float | None]]] = []
    for index, chunk in enumerate(batched(points, BATCH)):
        records = request(url, {
            "latitude": ",".join(f"{lat:.4f}" for lat, _ in chunk),
            "longitude": ",".join(f"{lon:.4f}" for _, lon in chunk),
            "daily": daily_variable,
            "start_date": start,
            "end_date": end,
            "timezone": "UTC",
        })
        for record in records:
            daily = record["daily"]
            out.append((daily["time"], daily[daily_variable]))
        print(f"    {min((index + 1) * BATCH, len(points))}/{len(points)} points", flush=True)
        time.sleep(SLEEP_S)
    return out


def select_reaches(reaches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pick reaches where two independent models agree on the flow."""
    candidates = [
        f for f in reaches
        if f["properties"]["catchment_km2"] >= MIN_CATCHMENT_KM2
    ]
    print(f"  {len(candidates)} reaches with catchment >= {MIN_CATCHMENT_KM2:.0f} km2")

    probe_means: dict[str, float] = load_cache("glofas_probe.json") or {}
    todo = [f for f in candidates if f["properties"]["id"] not in probe_means]

    if todo:
        print(f"  probing GloFAS for {len(todo)} reaches ({PROBE_START} to {PROBE_END})…")
        try:
            probes = fetch_series(
                FLOOD_URL, "river_discharge", [_midpoint(f) for f in todo],
                start=PROBE_START, end=PROBE_END,
            )
        except RuntimeError as exc:
            # Keep whatever the probe already learned so the next run resumes.
            save_cache("glofas_probe.json", probe_means)
            raise SystemExit(
                f"{exc}\nProbe progress cached ({len(probe_means)} reaches). "
                "Open-Meteo limits by hour — re-run later and it will continue."
            ) from exc

        for feature, (_, values) in zip(todo, probes):
            clean = [v for v in values if v is not None]
            probe_means[feature["properties"]["id"]] = (
                sum(clean) / len(clean) if clean else 0.0
            )
        save_cache("glofas_probe.json", probe_means)

    agreeing: list[dict[str, Any]] = []
    for feature in candidates:
        glofas_mean = probe_means.get(feature["properties"]["id"], 0.0)
        if glofas_mean <= 0:
            continue
        hydro = feature["properties"]["discharge_avg_m3s"]
        if hydro <= 0:
            continue
        ratio = glofas_mean / hydro
        if 1 / AGREEMENT_FACTOR <= ratio <= AGREEMENT_FACTOR:
            enriched = dict(feature)
            enriched["_ratio"] = round(ratio, 3)
            enriched["_glofas_mean"] = round(glofas_mean, 3)
            agreeing.append(enriched)

    print(f"  {len(agreeing)}/{len(candidates)} reaches agree within {AGREEMENT_FACTOR}x")

    # Spread the selection geographically. Grouping by main_river_id does not
    # work: it identifies the whole drainage system, so every Armenian reach
    # shares one value. Instead take the largest catchments first and greedily
    # skip any reach too close to one already chosen, which keeps the discharge
    # layer from collapsing onto a single trunk river.
    chosen: list[dict[str, Any]] = []
    for feature in sorted(agreeing, key=lambda f: -f["properties"]["catchment_km2"]):
        lat, lon = _midpoint(feature)
        if any(_rough_km(lat, lon, *_midpoint(other)) < MIN_SEPARATION_KM for other in chosen):
            continue
        chosen.append(feature)
        if len(chosen) >= MAX_REACHES:
            break

    print(f"  keeping {len(chosen)} reaches, at least {MIN_SEPARATION_KM:.0f} km apart")
    return chosen


def _rough_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular approximation — plenty for a separation threshold."""
    import math

    mean_lat = math.radians((lat1 + lat2) / 2)
    dx = (lon2 - lon1) * 111.32 * math.cos(mean_lat)
    dy = (lat2 - lat1) * 110.57
    return math.hypot(dx, dy)


def _midpoint(feature: dict[str, Any]) -> tuple[float, float]:
    coords = feature["geometry"]["coordinates"]
    if feature["geometry"]["type"] == "MultiLineString":
        coords = [c for part in coords for c in part]
    lon, lat = coords[len(coords) // 2]
    return lat, lon


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-discharge", action="store_true",
                        help="fetch precipitation only (much faster)")
    args = parser.parse_args()

    rows: list[dict[str, Any]] = []

    # -- precipitation, every observation point ----------------------------
    stations = json.loads((SEED / "stations.geojson").read_text())["features"]
    print(f"\n[precipitation] ERA5-Land daily, {len(stations)} observation points, "
          f"{START_DATE} to {END_DATE}")
    points = [(f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0])
              for f in stations]
    series = load_cache("precipitation_series.json")
    if series is None:
        series = fetch_series(ARCHIVE_URL, "precipitation_sum", points)
        save_cache("precipitation_series.json", series)

    for station, (dates, values) in zip(stations, series):
        feature_id = station["properties"]["id"]
        for stamp, value in zip(dates, values):
            rows.append({
                "feature_id": feature_id,
                "metric": "precipitation_mm",
                "timestamp": stamp,
                "value": "" if value is None else f"{value:.3f}",
                "unit": "mm",
                "source_id": "src-era5-precipitation",
                "status": "secondary",
            })
    print(f"  {len(rows):,} precipitation rows")

    # -- discharge, cross-validated reaches only ---------------------------
    reaches_path = SEED / "reaches.geojson"
    if not args.skip_discharge and reaches_path.exists():
        reaches = json.loads(reaches_path.read_text())["features"]
        print(f"\n[discharge] GloFAS daily, cross-validated against HydroRIVERS")
        chosen = select_reaches(reaches)

        if chosen:
            print("  fetching the full series for the selected reaches…")
            series = load_cache("discharge_series.json")
            if series is None or len(series) != len(chosen):
                series = fetch_series(FLOOD_URL, "river_discharge",
                                      [_midpoint(f) for f in chosen])
                save_cache("discharge_series.json", series)
            before = len(rows)
            for feature, (dates, values) in zip(chosen, series):
                feature_id = feature["properties"]["id"]
                for stamp, value in zip(dates, values):
                    rows.append({
                        "feature_id": feature_id,
                        "metric": "discharge_m3s",
                        "timestamp": stamp,
                        "value": "" if value is None else f"{value:.4f}",
                        "unit": "m3/s",
                        "source_id": "src-glofas-discharge",
                        "status": "secondary",
                    })
            print(f"  {len(rows) - before:,} discharge rows")

            # Record which reaches were validated, so the app can say so.
            (SEED / "validated_reaches.json").write_text(
                json.dumps(
                    [
                        {
                            "reach_id": f["properties"]["id"],
                            "catchment_km2": f["properties"]["catchment_km2"],
                            "hydrorivers_m3s": f["properties"]["discharge_avg_m3s"],
                            "glofas_mean_m3s": f["_glofas_mean"],
                            "agreement_ratio": f["_ratio"],
                        }
                        for f in chosen
                    ],
                    indent=2,
                ),
                encoding="utf-8",
            )
            print(f"  wrote data/seed/validated_reaches.json")

    output = SEED / "observations.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        # No id column: it was pure derived text and cost ~40% of the file.
        writer = csv.DictWriter(handle, fieldnames=[
            "feature_id", "metric", "timestamp", "value", "unit",
            "source_id", "status",
        ])
        writer.writeheader()
        writer.writerows(rows)

    print(f"\nwrote {output} ({len(rows):,} rows, {output.stat().st_size:,} bytes)")
    print("All values are real reanalysis output. Nothing here is simulated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
