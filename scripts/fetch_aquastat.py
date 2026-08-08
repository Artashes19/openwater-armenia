#!/usr/bin/env python3
"""National water-balance indicators for Armenia, from FAO AQUASTAT.

Source: https://data.opendata.am/dataset/armenia-aquastat-data — Open Data
Armenia's public-domain mirror of FAO's AQUASTAT country series, 1992-2020.

This is the first data in the project about water *use* rather than water
*presence*. Everything else says where water is, how much flows and how high
the lake stands. AQUASTAT says how much the country takes out, what for, and
how that compares with what is renewably available.

Attaches to the country feature, so it answers national questions and gives
regional answers a denominator to sit against.

AQUASTAT's own provenance symbols map cleanly onto this project's status
field, so they are carried through rather than flattened:

    (blank)  official value from a national source  -> official
    E        estimate calculated or yielded by FAO   -> secondary
    I        imputed (carried forward, interpolated) -> derived

A variable can appear as several rows with different symbols. They cover
disjoint years, so all three are kept and each row carries the status earned
by its own symbol. That means a 2020 withdrawal figure is marked official
while the 1997 one is marked derived, which is exactly right.

    python scripts/fetch_aquastat.py
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

CSV_URL = (
    "https://data.opendata.am/dataset/1c1a544c-a3c7-4db8-bb36-9175c998ba6f/"
    "resource/6ce9d4fc-3728-4c9d-a822-3c33ec22aa56/download/aquastat-armenia.csv"
)
SOURCE_ID = "src-aquastat-armenia"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

COUNTRY_FEATURE_ID = "admin:adm0:the-republic-of-armenia"

# AQUASTAT symbol -> this project's provenance status.
SYMBOL_STATUS = {"": "official", "E": "secondary", "I": "derived"}

# AQUASTAT variable prefix -> (metric key, unit, label, description).
# Matched on prefix because the published names carry their units in brackets.
WANTED: list[tuple[str, str, str, str, str]] = [
    ("Total water withdrawal (", "water_withdrawal_total_km3", "10^9 m3/yr",
     "Total water withdrawal",
     "All water taken from surface and groundwater sources in a year, for every purpose."),
    ("Agricultural water withdrawal (", "water_withdrawal_agriculture_km3", "10^9 m3/yr",
     "Agricultural water withdrawal",
     "Water withdrawn for irrigation, livestock and aquaculture."),
    ("Industrial water withdrawal (", "water_withdrawal_industry_km3", "10^9 m3/yr",
     "Industrial water withdrawal",
     "Water withdrawn for industry, including cooling for power generation."),
    ("Municipal water withdrawal (", "water_withdrawal_municipal_km3", "10^9 m3/yr",
     "Municipal water withdrawal",
     "Water withdrawn for public supply — households and connected services."),
    ("Fresh groundwater withdrawal (", "groundwater_withdrawal_km3", "10^9 m3/yr",
     "Fresh groundwater withdrawal",
     "Freshwater withdrawn from aquifers. The only national figure this project "
     "has for groundwater use; there is no spatial or per-well breakdown."),
    ("Fresh surface water withdrawal (", "surface_water_withdrawal_km3", "10^9 m3/yr",
     "Fresh surface water withdrawal",
     "Freshwater withdrawn from rivers, lakes and reservoirs."),
    ("Total renewable water resources (", "renewable_water_total_km3", "10^9 m3/yr",
     "Total renewable water resources",
     "Water renewably available per year from internal and inflowing sources."),
    ("Total renewable water resources per capita (", "renewable_water_per_capita_m3", "m3/person/yr",
     "Renewable water resources per capita",
     "Renewable water available per person per year. Below 1,700 is conventionally "
     "called water stress and below 1,000 scarcity, but those thresholds are a "
     "convention, not a law."),
    ("SDG 6.4.2. Water Stress (", "water_stress_pct", "%",
     "SDG 6.4.2 water stress",
     "Freshwater withdrawn as a percentage of available renewable resources, after "
     "environmental flow requirements. The official SDG indicator."),
    ("MDG 7.5. Freshwater withdrawal as % of total renewable water resources (",
     "withdrawal_of_renewable_pct", "%",
     "Withdrawal as % of renewable resources",
     "Freshwater withdrawal as a share of total renewable resources, without the "
     "environmental-flow adjustment the SDG indicator applies."),
    ("Dam capacity per capita (", "dam_capacity_per_capita_m3", "m3/person",
     "Dam capacity per capita",
     "Total dam storage capacity divided by population."),
    ("Area equipped for irrigation: total (", "irrigation_area_kha", "1000 ha",
     "Area equipped for irrigation",
     "Land equipped to be irrigated. Equipped is not the same as actually irrigated."),
    ("Municipal water withdrawal as % of total withdrawal (", "withdrawal_municipal_share_pct", "%",
     "Municipal share of withdrawal",
     "Public supply as a percentage of all water withdrawn."),
    ("Agricultural water withdrawal as % of total water withdrawal (",
     "withdrawal_agriculture_share_pct", "%",
     "Agricultural share of withdrawal",
     "Irrigation and livestock as a percentage of all water withdrawn."),
]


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


def parse_number(raw: Any) -> float | None:
    """AQUASTAT writes 2 621,79 — non-breaking-space groups, comma decimal."""
    if raw is None:
        return None
    text = str(raw).strip()
    if text in {"", "nan", "-", "—"}:
        return None
    text = text.replace("\xa0", "").replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def main() -> int:
    argparse.ArgumentParser().parse_args()
    print("[aquastat] Open Data Armenia mirror of FAO AQUASTAT")

    payload = _get(CSV_URL, "aquastat-armenia.csv")
    frame = pd.read_csv(io.BytesIO(payload), sep=";", dtype=str)
    years = [c for c in frame.columns if c.isdigit()]
    print(f"  {len(frame)} variable rows, years {years[0]}-{years[-1]}")

    rows: list[dict[str, Any]] = []
    metrics: dict[str, dict[str, Any]] = {}
    matched: set[str] = set()
    status_counts: dict[str, int] = {}

    for _, record in frame.iterrows():
        variable = str(record.get("Variable") or "")
        entry = next((w for w in WANTED if variable.startswith(w[0])), None)
        if entry is None:
            continue
        prefix, metric_key, unit, label, description = entry
        matched.add(prefix)

        symbol = str(record.get("Symbol") or "").strip()
        if symbol.lower() == "nan":
            symbol = ""
        status = SYMBOL_STATUS.get(symbol)
        if status is None:
            # An unrecognised symbol is reported, not silently upgraded.
            print(f"  ! unknown AQUASTAT symbol {symbol!r} on {variable[:50]}, treated as derived")
            status = "derived"

        metrics[metric_key] = {
            "key": metric_key,
            "label": label,
            "unit": unit,
            "description": description,
            "higher_is_better": None,
        }
        for year in years:
            value = parse_number(record.get(year))
            if value is None:
                continue
            rows.append({
                "feature_id": COUNTRY_FEATURE_ID,
                "metric": metric_key,
                "timestamp": f"{year}-12-31",
                "value": f"{value:.4f}",
                "unit": unit,
                "source_id": SOURCE_ID,
                "status": status,
            })
            status_counts[status] = status_counts.get(status, 0) + 1

    missing = [w[0] for w in WANTED if w[0] not in matched]
    if missing:
        print(f"  ! {len(missing)} requested variable(s) not present upstream:")
        for prefix in missing:
            print(f"      {prefix}")
    if not rows:
        raise SystemExit("No rows extracted — check the AQUASTAT column layout.")

    # A metric-year should not appear twice. The symbol series are disjoint by
    # year upstream, so a collision means that assumption has broken.
    seen: dict[tuple[str, str], str] = {}
    unique: list[dict[str, Any]] = []
    collisions = 0
    for row in rows:
        key = (row["metric"], row["timestamp"])
        if key in seen:
            collisions += 1
            continue
        seen[key] = row["value"]
        unique.append(row)
    if collisions:
        print(f"  ! {collisions} duplicate metric-year row(s) dropped — the AQUASTAT "
              f"symbol series are no longer disjoint, worth checking")

    output = SEED / "observations_aquastat.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, lineterminator="\n", fieldnames=[
            "feature_id", "metric", "timestamp", "value", "unit", "source_id", "status",
        ])
        writer.writeheader()
        writer.writerows(sorted(unique, key=lambda r: (r["metric"], r["timestamp"])))

    print(f"\n  extracted {len(unique)} national rows across {len(metrics)} metrics")
    print(f"  provenance: " + ", ".join(f"{k}={v}" for k, v in sorted(status_counts.items())))
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    source = {
        "id": SOURCE_ID,
        "name": "FAO AQUASTAT — Armenia national water indicators",
        "organization": "Food and Agriculture Organization of the United Nations",
        "url": "https://data.opendata.am/dataset/armenia-aquastat-data",
        "retrieved_at": date.today().isoformat(),
        "status": "official",
        "license": "Other (Public Domain)",
        "notes": (
            "National water-use accounting 1992-2020: withdrawal by sector, "
            "groundwater and surface split, renewable resources, SDG 6.4.2 "
            "water stress, dam capacity and irrigated area. These are COUNTRY "
            "totals — they cannot be broken down to a marz or a river, and must "
            "not be apportioned by area or population to imply a regional "
            "figure. Each row carries the status earned by AQUASTAT's own "
            "provenance symbol: a blank symbol is an official national value, "
            "E is an FAO estimate (recorded as secondary) and I is imputed by "
            "carry-forward or interpolation (recorded as derived). So the "
            "status varies year to year within one metric, and that is correct. "
            "The series ends in 2020 and is not being updated here."
        ),
    }
    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(source)
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} in sources.json")

    metrics_path = SEED / "metrics.json"
    existing = json.loads(metrics_path.read_text()) if metrics_path.exists() else []
    existing = [m for m in existing if m["key"] not in metrics] + list(metrics.values())
    metrics_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {len(metrics)} metrics in metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
