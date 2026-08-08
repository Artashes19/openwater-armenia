#!/usr/bin/env python3
"""Dekadal rainfall and its long-term anomaly, per marz, from CHIRPS via HDX.

Source: https://data.humdata.org/dataset/arm-rainfall-subnational — CHIRPS v2
(Climate Hazards Group InfraRed Precipitation with Station data), aggregated to
administrative units by WFP/VAM and published on the Humanitarian Data
Exchange under CC BY.

Why this matters more than another precipitation series: the project already
holds ERA5 for 2023-2025, so it can say a month was dry, but it cannot say
whether that is *unusual*. CHIRPS ships the long-term average and the anomaly
already computed against a 1981-present baseline. That turns "less rain than
last month" into "38% below the long-term normal for this dekad" — and the
agent does not have to compute the baseline itself, which is exactly the kind
of arithmetic that should never be left to a model.

A dekad is a 10-day period; there are 36 per year, starting on the 1st, 11th
and 21st of each month. Values are stamped on the first day of their dekad.

Attaches to the 11 marz features already in the admin layer. The PCODE-to-marz
mapping is not guessed: it is taken from OCHA's Common Operational Dataset for
Armenia and matched to our features by name, and any marz that fails to match
is reported rather than dropped silently.

    python scripts/fetch_chirps.py [--start 2015-01-01]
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

RAINFALL_URL = (
    "https://data.humdata.org/dataset/06b5227a-f6d2-450f-903e-aff35f740e1b/"
    "resource/40d2bfd4-9ba9-422e-8276-09f620e7c34d/download/arm-rainfall-subnat-full.csv"
)
# OCHA Common Operational Dataset — the authority for PCODE <-> marz name.
COD_URL = (
    "https://data.humdata.org/dataset/37b89555-ef3e-4b26-a1ba-070318016853/"
    "resource/ace32729-a3a6-4522-8641-db8478085650/download/arm_admin_boundaries.xlsx"
)

SOURCE_ID = "src-chirps-rainfall"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

# CHIRPS column -> (metric key, unit). Only ADM1 rows are used.
COLUMN_METRICS: list[tuple[str, str, str]] = [
    ("rfh", "precip_dekad_mm", "mm"),
    ("rfh_avg", "precip_dekad_normal_mm", "mm"),
    ("rfq", "precip_dekad_anomaly_pct", "%"),
    ("r3h", "precip_3month_mm", "mm"),
    ("r3h_avg", "precip_3month_normal_mm", "mm"),
    ("r3q", "precip_3month_anomaly_pct", "%"),
]


def _get(url: str, cache_name: str) -> bytes:
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / cache_name
    if cached.exists():
        print(f"  cached  {cache_name}")
        return cached.read_bytes()
    print(f"  GET     {url[:90]}...")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    cached.write_bytes(payload)
    print(f"  saved   {cache_name} ({len(payload):,} bytes)")
    return payload


def marz_lookup() -> dict[str, str]:
    """ADM1 PCODE -> our marz feature id, matched by name against the COD.

    Refuses to guess. Every marz that does not match by name is reported and
    left out, because a silently mismatched pcode would attach one province's
    rainfall to another and nothing downstream would notice.
    """
    cod = pd.read_excel(io.BytesIO(_get(COD_URL, "arm_admin_boundaries.xlsx")), sheet_name="arm_admin1")
    admin = json.loads((SEED / "admin.geojson").read_text(encoding="utf-8"))
    ours = {
        f["properties"]["name"].strip().casefold(): f["properties"]["id"]
        for f in admin["features"]
        if f["properties"].get("admin_level") == "marz"
    }

    mapping: dict[str, str] = {}
    unmatched: list[str] = []
    for _, record in cod.iterrows():
        name = str(record["adm1_name"]).strip()
        feature_id = ours.get(name.casefold())
        if feature_id is None:
            unmatched.append(name)
            continue
        mapping[str(record["adm1_pcode"]).strip()] = feature_id

    if unmatched:
        print(f"  ! {len(unmatched)} COD marz name(s) matched no feature: {', '.join(unmatched)}")
    missing = set(ours.values()) - set(mapping.values())
    if missing:
        print(f"  ! {len(missing)} of our marzes got no pcode: {', '.join(sorted(missing))}")
    print(f"  mapped {len(mapping)}/11 marzes by name against the OCHA COD")
    return mapping


def build_source(rows: int, first: str, last: str) -> dict[str, Any]:
    return {
        "id": SOURCE_ID,
        "name": "CHIRPS dekadal rainfall and anomalies by marz (via HDX)",
        "organization": "Climate Hazards Center / WFP VAM, via Humanitarian Data Exchange",
        "url": "https://data.humdata.org/dataset/arm-rainfall-subnational",
        "retrieved_at": date.today().isoformat(),
        "status": "secondary",
        "license": "CC BY 4.0",
        "notes": (
            f"{rows:,} rows, {first} to {last}, per marz. CHIRPS v2 blends "
            "infrared satellite estimates with station data on a 0.05 degree "
            "grid; it is a gridded estimate, not a rain gauge, and the marz "
            "figure is an area average that hides local variation across "
            "mountain terrain. Its value here is the baseline: the *_normal_mm "
            "metrics are the 1981-present long-term average for that dekad and "
            "the *_anomaly_pct metrics are the published percentage of normal, "
            "so a dry spell can be called unusual or ordinary against 40+ years "
            "rather than against the three years of ERA5 in this snapshot. "
            "A dekad is a 10-day period stamped on its first day; values are "
            "not daily. Recent dekads carry version=prelim upstream and may be "
            "revised."
        ),
    }


def build_metrics() -> list[dict[str, Any]]:
    return [
        {
            "key": "precip_dekad_mm",
            "label": "Rainfall, 10-day total",
            "unit": "mm",
            "description": (
                "CHIRPS rainfall accumulated over a 10-day dekad, averaged across "
                "the marz. Stamped on the first day of the dekad."
            ),
            "higher_is_better": None,
        },
        {
            "key": "precip_dekad_normal_mm",
            "label": "Rainfall 10-day long-term average",
            "unit": "mm",
            "description": (
                "The 1981-present average rainfall for this dekad of the year. "
                "The baseline to compare precip_dekad_mm against — it is a "
                "climatological normal, not a measurement of this year."
            ),
            "higher_is_better": None,
        },
        {
            "key": "precip_dekad_anomaly_pct",
            "label": "Rainfall anomaly, 10-day",
            "unit": "%",
            "description": (
                "Rainfall as a percentage of the long-term average for this "
                "dekad. 100 means normal, 50 means half the usual, 200 double. "
                "Published by the source; not computed here."
            ),
            "higher_is_better": None,
        },
        {
            "key": "precip_3month_mm",
            "label": "Rainfall, 3-month rolling total",
            "unit": "mm",
            "description": "CHIRPS rainfall accumulated over the preceding three months.",
            "higher_is_better": None,
        },
        {
            "key": "precip_3month_normal_mm",
            "label": "Rainfall 3-month long-term average",
            "unit": "mm",
            "description": "The 1981-present average three-month rainfall ending at this dekad.",
            "higher_is_better": None,
        },
        {
            "key": "precip_3month_anomaly_pct",
            "label": "Rainfall anomaly, 3-month",
            "unit": "%",
            "description": (
                "Three-month rainfall as a percentage of its long-term average. "
                "The better indicator of drought than the 10-day figure, because "
                "it smooths single storms."
            ),
            "higher_is_better": None,
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2015-01-01", help="earliest dekad to keep")
    args = parser.parse_args()

    print("[chirps] HDX arm-rainfall-subnational")
    mapping = marz_lookup()
    if not mapping:
        raise SystemExit("No marz mapped — refusing to write rainfall against unknown areas.")

    payload = _get(RAINFALL_URL, "arm-rainfall-subnat-full.csv")
    frame = pd.read_csv(io.BytesIO(payload), dtype=str)
    # The second row is a HXL tag row, not data.
    frame = frame[~frame["date"].astype(str).str.startswith("#")]
    frame = frame[frame["adm_level"].astype(str) == "1"]
    frame = frame[frame["date"] >= args.start]
    print(f"  {len(frame):,} ADM1 dekad rows from {args.start}")

    rows: list[dict[str, Any]] = []
    unmapped: set[str] = set()
    for _, record in frame.iterrows():
        feature_id = mapping.get(str(record["PCODE"]).strip())
        if feature_id is None:
            unmapped.add(str(record["PCODE"]))
            continue
        for column, metric, unit in COLUMN_METRICS:
            raw = record.get(column)
            if raw is None or str(raw).strip() in {"", "nan"}:
                continue  # a gap stays a gap; never a zero
            try:
                value = float(raw)
            except ValueError:
                continue
            rows.append({
                "feature_id": feature_id,
                "metric": metric,
                "timestamp": str(record["date"]),
                "value": f"{value:.4f}",
                "unit": unit,
                "source_id": SOURCE_ID,
                "status": "secondary",
            })

    if unmapped:
        print(f"  ! {len(unmapped)} unmapped PCODE(s) skipped: {', '.join(sorted(unmapped))}")
    if not rows:
        raise SystemExit("No rows extracted — check the HDX column layout.")

    output = SEED / "observations_chirps.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, lineterminator="\n", fieldnames=[
            "feature_id", "metric", "timestamp", "value", "unit", "source_id", "status",
        ])
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["feature_id"], r["metric"], r["timestamp"])))

    by_metric: dict[str, int] = {}
    for row in rows:
        by_metric[row["metric"]] = by_metric.get(row["metric"], 0) + 1
    stamps = [r["timestamp"] for r in rows]
    print(f"\n  extracted {len(rows):,} rows:")
    for metric, count in sorted(by_metric.items()):
        print(f"    {metric:28s} {count:7,d}")
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(build_source(len(rows), min(stamps), max(stamps)))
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
