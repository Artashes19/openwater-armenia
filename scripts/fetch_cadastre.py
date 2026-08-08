#!/usr/bin/env python3
"""Extract official water data from Armenia's State Water Cadastre.

Source: http://swcadastre.env.am/Sevan.aspx — Ջրային պետական կադաստր, published
by the Ministry of Environment. This is the first genuinely OFFICIAL source in
the catalogue; everything else is modelled or crowd-sourced.

What it yields, per year 2015-2025 plus a current daily reading:

  lake_level_m           Lake Sevan's actual surface level
  lake_level_required_m  The level required by the Law on Lake Sevan
  release_mcm            Water released from the lake
  tunnel_inflow_mcm      Inflow through the Arpa-Sevan tunnel
  reservoir_fill_mcm     Annual maximum fill, per reservoir

The actual-versus-required pair is the point: it is a legally defined target,
so the gap between them is a fact about compliance, not an interpretation.

The agent never reads this page. The page becomes rows with a source id, and
the agent reads rows. Writes data/seed/observations_cadastre.csv.

    python scripts/fetch_cadastre.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import urllib.request
from datetime import date
from io import StringIO
from pathlib import Path
from typing import Any

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

BASE_URL = "http://swcadastre.env.am"
SEVAN_URL = f"{BASE_URL}/Sevan.aspx"
SOURCE_ID = "src-swcadastre-sevan"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

SEVAN_FEATURE_ID = "lake:lake-sevan:36956"

# Armenian row labels in the annual table -> our metric keys. Matched on a
# distinctive substring because the full labels carry units and punctuation
# that have varied between page revisions.
ANNUAL_ROW_METRICS: list[tuple[str, str, str]] = [
    ("բաց թողնված ջրաքանակ", "release_mcm", "mln m3"),
    ("Արփա-Սևան", "tunnel_inflow_mcm", "mln m3"),
    ("փաստացի մակարդակ", "lake_level_m", "m"),
    ("ըստ Սևանի օրենք", "lake_level_required_m", "m"),
]

# Reservoir rows in the annual-fill table -> our reservoir feature ids.
RESERVOIR_FEATURE_IDS: dict[str, str] = {
    "Ապարան": "reservoir:aparan-reservoir:13150804",
    "Ազատ": "reservoir:azat-reservoir:17884226",
    "Մարմարիկ": "reservoir:96e45afd:189605501",
}

# The daily panel: label substring -> (metric, unit). Its feature is Sevan.
DAILY_ROW_METRICS: list[tuple[str, str, str]] = [
    ("Սևանա լճի մակարդակ", "lake_level_m", "m"),
]


def fetch_page(force: bool = False) -> str:
    """Download the page, keeping a dated raw copy on the data root."""
    RAW.mkdir(parents=True, exist_ok=True)
    snapshot = RAW / f"swcadastre_sevan_{date.today().isoformat()}.html"
    if snapshot.exists() and not force:
        print(f"  cached  {snapshot.name}")
        return snapshot.read_text(encoding="utf-8", errors="replace")

    print(f"  GET     {SEVAN_URL}")
    request = urllib.request.Request(SEVAN_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:
        payload = response.read()
    text = payload.decode("utf-8", errors="replace")
    snapshot.write_text(text, encoding="utf-8")
    print(f"  saved   {snapshot.name} ({len(payload):,} bytes)")
    return text


def _number(value: Any) -> float | None:
    """Parse a cell. Returns None for blanks — never 0."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text in {"", "nan", "-", "—"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _year_from_header(header: Any) -> str | None:
    """Headers are either '31.12.2015' or a bare '2018'.

    A bare header for the CURRENT year is year-to-date, not a completed year.
    Stamping it 31 December would make a partial figure read as final, so it
    gets the retrieval date instead — which is what the value actually is.
    An explicit '31.12.2025' is taken at face value.
    """
    text = str(header).strip()
    if match := re.search(r"(\d{2})\.(\d{2})\.(\d{4})", text):
        day, month, year = match.groups()
        return f"{year}-{month}-{day}"
    if match := re.fullmatch(r"(\d{4})(\.0)?", text):
        year = int(match.group(1))
        today = date.today()
        if year >= today.year:
            return today.isoformat()
        return f"{year}-12-31"
    return None


def _date_from_header(header: Any) -> str | None:
    if match := re.search(r"(\d{2})\.(\d{2})\.(\d{4})", str(header)):
        day, month, year = match.groups()
        return f"{year}-{month}-{day}"
    return None


def rows_from_annual_table(table: pd.DataFrame) -> list[dict[str, Any]]:
    """The Sevan-by-year table: metrics down the rows, years across the columns."""
    rows: list[dict[str, Any]] = []
    years = {
        column: stamp
        for column in table.columns[1:]
        if (stamp := _year_from_header(column))
    }
    if not years:
        return rows

    label_column = table.columns[0]
    for _, record in table.iterrows():
        label = str(record[label_column])
        metric = unit = None
        for needle, key, metric_unit in ANNUAL_ROW_METRICS:
            if needle in label:
                metric, unit = key, metric_unit
                break
        if metric is None:
            continue
        for column, stamp in years.items():
            value = _number(record[column])
            if value is None:
                continue
            rows.append({
                "feature_id": SEVAN_FEATURE_ID,
                "metric": metric,
                "timestamp": stamp,
                "value": f"{value:.4f}",
                "unit": unit,
                "source_id": SOURCE_ID,
                "status": "official",
            })
    return rows


def rows_from_reservoir_table(table: pd.DataFrame) -> list[dict[str, Any]]:
    """Annual maximum fill, one row per reservoir."""
    rows: list[dict[str, Any]] = []
    years = {
        column: stamp
        for column in table.columns[1:]
        if (stamp := _year_from_header(column))
    }
    if not years:
        return rows

    label_column = table.columns[0]
    for _, record in table.iterrows():
        label = str(record[label_column])
        feature_id = next(
            (fid for name, fid in RESERVOIR_FEATURE_IDS.items() if name in label), None
        )
        if feature_id is None:
            # An unmapped reservoir is skipped loudly rather than guessed at.
            print(f"  ! no feature mapped for reservoir row: {label[:50]}")
            continue
        for column, stamp in years.items():
            value = _number(record[column])
            if value is None:
                continue
            rows.append({
                "feature_id": feature_id,
                "metric": "reservoir_fill_mcm",
                "timestamp": stamp,
                "value": f"{value:.4f}",
                "unit": "mln m3",
                "source_id": SOURCE_ID,
                "status": "official",
            })
    return rows


def rows_from_daily_table(table: pd.DataFrame) -> list[dict[str, Any]]:
    """The two-column current/previous-year daily panel."""
    rows: list[dict[str, Any]] = []
    header = table.iloc[0]
    dates = {
        index: stamp
        for index, cell in enumerate(header)
        if index > 0 and (stamp := _date_from_header(cell))
    }
    if not dates:
        return rows

    for _, record in table.iloc[1:].iterrows():
        label = str(record.iloc[0])
        metric = unit = None
        for needle, key, metric_unit in DAILY_ROW_METRICS:
            if needle in label:
                metric, unit = key, metric_unit
                break
        if metric is None:
            continue
        for index, stamp in dates.items():
            value = _number(record.iloc[index])
            if value is None:
                continue
            rows.append({
                "feature_id": SEVAN_FEATURE_ID,
                "metric": metric,
                "timestamp": stamp,
                "value": f"{value:.4f}",
                "unit": unit,
                "source_id": SOURCE_ID,
                "status": "official",
            })
    return rows


def build_source() -> dict[str, Any]:
    return {
        "id": SOURCE_ID,
        "name": "State Water Cadastre of Armenia — Lake Sevan and reservoirs",
        "organization": "Ministry of Environment of the Republic of Armenia",
        "url": SEVAN_URL,
        "retrieved_at": date.today().isoformat(),
        "status": "official",
        "license": "Public sector information, Republic of Armenia",
        "notes": (
            "Official published figures: Lake Sevan's actual level, the level "
            "required by the Law on Lake Sevan, releases, Arpa-Sevan tunnel "
            "inflow, and annual maximum reservoir fill. Extracted from the "
            "cadastre's HTML tables into structured rows; the agent reads the "
            "rows, never the page. Annual values are stamped 31 December of "
            "their year."
        ),
    }


def build_metrics() -> list[dict[str, Any]]:
    """Metrics this source introduces. A source brings its own definitions."""
    return [
        {
            "key": "lake_level_m",
            "label": "Lake surface level",
            "unit": "m",
            "description": (
                "Official surface level above sea level. For Lake Sevan, annual "
                "year-end values plus the latest daily reading."
            ),
            "higher_is_better": None,
        },
        {
            "key": "lake_level_required_m",
            "label": "Level required by the Law on Lake Sevan",
            "unit": "m",
            "description": (
                "The level the Law on Lake Sevan sets as the target for that year. "
                "A legal requirement, not a measurement — compare it against "
                "lake_level_m to state the shortfall or surplus."
            ),
            "higher_is_better": None,
        },
        {
            "key": "release_mcm",
            "label": "Water released from the lake",
            "unit": "mln m3",
            "description": "Official annual volume released from Lake Sevan.",
            "higher_is_better": None,
        },
        {
            "key": "tunnel_inflow_mcm",
            "label": "Arpa-Sevan tunnel inflow",
            "unit": "mln m3",
            "description": "Official annual volume delivered into Lake Sevan by the Arpa-Sevan tunnel.",
            "higher_is_better": None,
        },
        {
            "key": "reservoir_fill_mcm",
            "label": "Reservoir annual maximum fill",
            "unit": "mln m3",
            "description": "Official annual maximum stored volume, per reservoir.",
            "higher_is_better": None,
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-download today's snapshot")
    args = parser.parse_args()

    print(f"[cadastre] {SEVAN_URL}")
    html = fetch_page(args.force)
    tables = pd.read_html(StringIO(html))
    print(f"  {len(tables)} tables on the page")

    rows: list[dict[str, Any]] = []
    for table in tables:
        if table.shape[0] < 1 or table.shape[1] < 2:
            continue
        header_text = " ".join(str(c) for c in table.columns)
        if "Տարի" in header_text:
            first_column = " ".join(str(v) for v in table.iloc[:, 0])
            if any(name in first_column for name in RESERVOIR_FEATURE_IDS):
                rows.extend(rows_from_reservoir_table(table))
            else:
                rows.extend(rows_from_annual_table(table))
        elif "Ամսաթիվ" in str(table.iloc[0, 0]):
            rows.extend(rows_from_daily_table(table))

    if not rows:
        raise SystemExit(
            "No rows extracted. The cadastre page layout has probably changed — "
            "inspect the raw snapshot under $OPENWATER_DATA_ROOT/raw before trusting this."
        )

    # Same date can appear in both the daily panel and the annual table.
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        key = (row["feature_id"], row["metric"], row["timestamp"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)

    output = SEED / "observations_cadastre.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "feature_id", "metric", "timestamp", "value", "unit", "source_id", "status",
        ])
        writer.writeheader()
        writer.writerows(sorted(unique, key=lambda r: (r["metric"], r["timestamp"])))

    by_metric: dict[str, int] = {}
    for row in unique:
        by_metric[row["metric"]] = by_metric.get(row["metric"], 0) + 1
    print(f"\n  extracted {len(unique)} official rows:")
    for metric, count in sorted(by_metric.items()):
        print(f"    {metric:24s} {count:4d}")
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    # Merge the source into the catalogue, replacing any earlier entry.
    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(build_source())
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} (status: official) in sources.json")

    # Same for metrics: this source declares the metrics it introduces.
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
