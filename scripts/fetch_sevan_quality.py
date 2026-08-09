#!/usr/bin/env python3
"""Lake Sevan water-quality status classes, 2022-2023.

Source: https://data.opendata.am/dataset/daily-monitoring-of-rivers-lakes-and-water-reservoirs
— published by Armenia's Ministry of Environment, mirrored public-domain on
Open Data Armenia.

This is the project's FIRST water-quality data of any kind. Everything before
it describes how much water there is and where; nothing said anything about
what is in it.

What the source actually publishes is not a laboratory value but a **status
class**: monitoring points on Great Sevan and Small Sevan are assigned a class
from 1 (best) to 5 (worst) by physico-chemical determinands, plus an overall
class per point. That overall class already applies the "one out, all out"
rule — it is the worst-performing element, not an average.

So the metric written here is ordinal, not a measurement:

  water_quality_class   1-5, LOWER IS BETTER

One row per monitoring point per month, so an aggregate over a period returns
the mean, the best and the worst class across points rather than collapsing
them. The determinands that drove each class are carried on the row's own
provenance but not turned into numbers, because the source does not publish
numbers — inventing a concentration from a class would be exactly the kind of
confident fabrication this project exists to avoid.

    python scripts/fetch_sevan_quality.py
"""
from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import io
import json
import os
import re
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

XLSX_URL = (
    "https://data.opendata.am/dataset/cac76de3-794e-4807-b401-40269573dbf3/"
    "resource/330ac6be-97e7-4238-8487-137059a2a7d3/download/sevanlake_01_2023.xlsx"
)
SOURCE_ID = "src-sevan-water-quality"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

SEVAN_FEATURE_ID = "lake:lake-sevan:36956"

MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}

# Armenian ordinals: 1-ին, 2-րդ ... 5-րդ.
ORDINAL = re.compile(r"^\s*([1-5])\s*-?\s*(?:ին|րդ)?\s*$")

# Column positions in every sheet (they share one layout).
COL_LOCATION = 2
COL_DETERMINANDS = 3
COL_CLASS_PHYSCHEM = 4
COL_CLASS_OVERALL = 5


def _get(url: str, cache_name: str) -> bytes:
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / cache_name
    if cached.exists():
        print(f"  cached  {cache_name}")
        return cached.read_bytes()
    print(f"  GET     {url[:88]}...")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    cached.write_bytes(payload)
    print(f"  saved   {cache_name} ({len(payload):,} bytes)")
    return payload


def parse_class(cell: Any) -> int | None:
    if cell is None:
        return None
    match = ORDINAL.match(str(cell).strip())
    return int(match.group(1)) if match else None


def sheet_period(sheet: str, running_year: int) -> tuple[str, str] | None:
    """Sheet name -> (timestamp, human label).

    Names look like 'January', 'May BS, SS', 'October 115-131',
    'January BS, SS 2023' or '2022 BS, SS'. Most name no year at all.

    The year therefore has to come from position in the workbook: sheets run in
    chronological order, so a sheet naming a year sets the year for the sheets
    that follow it. Without this the trailing 'February BS, SS' — which sits
    after 'January BS, SS 2023' and is plainly February 2023 — would be dated
    2022 and collide with the February 2022 sheet.

    A sheet with a year but no month is an annual summary, stamped 31 December.
    """
    text = sheet.strip()
    stated = re.search(r"\b(20\d{2})\b", text)
    year = int(stated.group(1)) if stated else running_year
    lowered = text.lower()
    for name, number in MONTHS.items():
        if name in lowered:
            last = calendar.monthrange(year, number)[1]
            return f"{year}-{number:02d}-{last:02d}", f"{name.title()} {year}"
    if stated:
        return f"{year}-12-31", f"{year} annual"
    return None


def main() -> int:
    argparse.ArgumentParser().parse_args()
    print("[sevan-quality] Ministry of Environment via Open Data Armenia")

    payload = _get(XLSX_URL, "sevanlake_quality_2022_2023.xlsx")
    book = pd.ExcelFile(io.BytesIO(payload))
    print(f"  {len(book.sheet_names)} sheets")

    rows: list[dict[str, Any]] = []
    unparsed: list[str] = []
    per_sheet: dict[str, int] = {}

    running_year = 2022  # the workbook opens on 2022 and runs forward
    for sheet in book.sheet_names:
        if stated := re.search(r"\b(20\d{2})\b", sheet):
            running_year = int(stated.group(1))
        period = sheet_period(sheet, running_year)
        if period is None:
            unparsed.append(sheet)
            continue
        timestamp, label = period

        frame = book.parse(sheet, header=None)
        # Location spans several rows via merged cells; carry it downward.
        if frame.shape[1] <= COL_CLASS_OVERALL:
            unparsed.append(sheet)
            continue
        frame[COL_LOCATION] = frame[COL_LOCATION].ffill()

        seen_locations: set[str] = set()
        kept = 0
        for _, record in frame.iterrows():
            overall = parse_class(record.get(COL_CLASS_OVERALL))
            if overall is None:
                continue
            location = str(record.get(COL_LOCATION) or "").strip()
            if not location or location.lower() == "nan":
                continue
            # The overall class is stated once per location; later rows in the
            # same block repeat only the per-determinand class.
            key = f"{location}|{timestamp}"
            if key in seen_locations:
                continue
            seen_locations.add(key)

            rows.append({
                "record_id": "obs:" + hashlib.sha256(
                    f"{SOURCE_ID}\x1f{SEVAN_FEATURE_ID}\x1f{timestamp}\x1f"
                    f"{sheet.strip()}\x1f{location}"
                    .encode("utf-8")
                ).hexdigest()[:20],
                "feature_id": SEVAN_FEATURE_ID,
                "metric": "water_quality_class",
                "timestamp": timestamp,
                "value": f"{overall:.4f}",
                "unit": "class",
                "source_id": SOURCE_ID,
                "status": "official",
                "_location": location,
                "_label": label,
                "_sheet": sheet.strip(),
            })
            kept += 1
        per_sheet[sheet] = kept

    if unparsed:
        print(f"  ! {len(unparsed)} sheet(s) could not be dated and were skipped: "
              f"{', '.join(s.strip() for s in unparsed)}")
    if not rows:
        raise SystemExit("No classes extracted — the workbook layout has changed.")

    for sheet, count in per_sheet.items():
        print(f"    {sheet.strip():<24} {count:3d} monitoring points")

    # The internal columns are for the log only; the CSV keeps the shared schema.
    output = SEED / "observations_sevan_quality.csv"
    fields = [
        "record_id", "feature_id", "metric", "timestamp", "value", "unit",
        "source_id", "status",
    ]
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in sorted(rows, key=lambda r: (r["timestamp"], r["_location"])):
            writer.writerow({k: row[k] for k in fields})

    classes = sorted({int(float(r["value"])) for r in rows})
    stamps = sorted({r["timestamp"] for r in rows})
    print(f"\n  extracted {len(rows)} status-class rows over {len(stamps)} periods")
    print(f"  classes present: {classes}  (1 best, 5 worst)")
    print(f"  period range: {stamps[0]} to {stamps[-1]}")
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    source = {
        "id": SOURCE_ID,
        "name": "Lake Sevan water-quality status classes, 2022-2023",
        "organization": "Ministry of Environment of the Republic of Armenia",
        "url": "https://data.opendata.am/dataset/daily-monitoring-of-rivers-lakes-and-water-reservoirs",
        "retrieved_at": date.today().isoformat(),
        "status": "official",
        "license": "Other (Public Domain)",
        "notes": (
            f"{len(rows)} monthly status classes for monitoring points on Great "
            "and Small Sevan, {0} to {1}. THIS IS AN ORDINAL CLASS, NOT A "
            "MEASUREMENT: 1 is best and 5 is worst, and the value cannot be "
            "averaged with, converted into, or reported as a concentration. The "
            "source publishes no laboratory numbers, so none are given here. "
            "The overall class already applies the worst-performing-element "
            "rule, so it is not an average of the determinands. Several "
            "monitoring points and depths are recorded per month, each as its "
            "own row, so aggregating a period returns the best, mean and worst "
            "class across points — the maximum is the worst point, not an "
            "outlier to discard. Covers 2022 and the first months of 2023 only; "
            "there is no earlier or later water-quality data in this snapshot, "
            "and none at all for any other lake or river."
        ).format(stamps[0], stamps[-1]),
    }
    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(source)
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} (status: official) in sources.json")

    metric = {
        "key": "water_quality_class",
        "label": "Water status class",
        "unit": "class",
        "description": (
            "Official water status class by physico-chemical determinands, 1 "
            "(best) to 5 (worst). An ORDINAL CLASS, not a measured "
            "concentration — do not average it with other metrics or describe "
            "it as a level of any substance. The class already reflects the "
            "worst-performing determinand at that point."
        ),
        "higher_is_better": False,
    }
    metrics_path = SEED / "metrics.json"
    metrics = json.loads(metrics_path.read_text()) if metrics_path.exists() else []
    metrics = [m for m in metrics if m["key"] != metric["key"]] + [metric]
    metrics_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print("  registered 1 metric in metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
