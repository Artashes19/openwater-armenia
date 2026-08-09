#!/usr/bin/env python3
"""Official per-marz water abstraction, use and discharge, from Armstat.

Source: https://armstat.am/en/?nid=82&id=2696 — "Marzes of the Republic of
Armenia and Yerevan city in figures, 2024", chapter ԲՆԱՊԱՀՊԱՆՈՒԹՅԱՆ ՈԼՈՐՏ /
NATURE SPHERE (marzer_2024_16.pdf), published by the Statistical Committee of
the Republic of Armenia.

This is the source the project was missing. Until now the only water-use
figures were AQUASTAT national totals, which cannot legitimately be broken
down to a marz — so a per-region demand map had to apportion them by
population, and that is a guess dressed as an analysis.

Armstat publishes the real thing, per marz, per year:

  water_abstraction_mcm        total abstracted
  water_consumption_mcm        total used
  water_transit_loss_mcm       lost in transit
  wastewater_discharge_mcm     wastewater discharged
  water_use_drinking_mcm       drinking and domestic
  water_use_industry_mcm       industry, communal and building
  water_use_agriculture_mcm    agriculture, fish breeding and forestry

The agriculture column is the one that matters most. Irrigation is roughly
87% of Armenia's water use, and it is wildly uneven: Ararat alone used
799.3 mln m3 on agriculture in 2023, more than a third of the national total,
while Lori used 3.0. Any regional water analysis that leaves it out will rank
the wrong places as stressed.

Parsing note: each table row ends with the marz name in Latin script, which is
what the rows are matched on — the Armenian names carry combining characters
that vary between PDF revisions. Any row whose name does not match a marz
feature is reported, never guessed at.

    python scripts/fetch_armstat_water.py
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

PDF_URL = "https://armstat.am/file/article/marzer_2024_16.pdf"
LANDING = "https://armstat.am/en/?nid=82&id=2696"
SOURCE_ID = "src-armstat-water"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

# Latin name as printed at the end of each row -> our feature id.
NAME_TO_FEATURE = {
    "REPUBLIC OF": "admin:adm0:the-republic-of-armenia",
    "ARMENIA": "admin:adm0:the-republic-of-armenia",
    "YEREVAN CITY": "admin:adm1:yerevan",
    "ARAGATSOTN": "admin:adm1:aragatsotn",
    "ARARAT": "admin:adm1:ararat",
    "ARMAVIR": "admin:adm1:armavir",
    "GEGHARKUNIK": "admin:adm1:gegharkunik",
    "LORI": "admin:adm1:lori",
    "KOTAYK": "admin:adm1:kotayk",
    "SHIRAK": "admin:adm1:shirak",
    "SYUNIK": "admin:adm1:syunik",
    "VAYOTS DZOR": "admin:adm1:vayots-dzor",
    "TAVUSH": "admin:adm1:tavush",
}
ROW_NAMES = sorted(NAME_TO_FEATURE, key=len, reverse=True)

# The four-column "by purpose" table, in printed order.
PURPOSE_METRICS = [
    ("water_consumption_mcm", "Total water consumption"),
    ("water_use_drinking_mcm", "Drinking and domestic"),
    ("water_use_industry_mcm", "Industry, communal and building"),
    ("water_use_agriculture_mcm", "Agriculture, fish breeding and forestry"),
]

# The twelve-column headline table: three years for each of four measures.
HEADLINE_METRICS = [
    "water_abstraction_mcm",
    "water_consumption_mcm",
    "water_transit_loss_mcm",
    "wastewater_discharge_mcm",
]
HEADLINE_YEARS = [2021, 2022, 2023]

NUMBER = re.compile(r"\d[\d  ]*\.\d+|\b\d[\d  ]*\b")

# The chapter holds several tables that all end their rows with the same marz
# names, so parsing must stop at the next heading. Without this the wastewater
# and environmental-tax tables below were read as water-use rows, producing
# figures like 1 893.6 mln m3 of consumption for Syunik.
STOP_HEADINGS = (
    "WASTE WATER DISCHARGE",
    "ENVIRONMENTAL TAXES",
    "CURRENT EXPENDITURES",
    "EMISSIONS FROM STATIONARY",
    "AMOUNT OF CAPTURED",
)


def fetch_pdf(force: bool = False) -> bytes:
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / "armstat_marzer_2024_nature.pdf"
    if cached.exists() and not force:
        print(f"  cached  {cached.name}")
        return cached.read_bytes()
    print(f"  GET     {PDF_URL}")
    request = urllib.request.Request(PDF_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        payload = response.read()
    cached.write_bytes(payload)
    print(f"  saved   {cached.name} ({len(payload):,} bytes)")
    return payload


def row_name(line: str) -> str | None:
    stripped = line.strip()
    for name in ROW_NAMES:
        if stripped.endswith(name):
            return name
    return None


def numbers_in(line: str) -> list[float]:
    """Every figure on the row. Armstat groups thousands with spaces."""
    out: list[float] = []
    for match in NUMBER.finditer(line):
        text = match.group().replace(" ", "").replace(" ", "")
        try:
            out.append(float(text))
        except ValueError:
            continue
    return out


def parse(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    unmatched: list[str] = []

    lines = [ln for ln in text.splitlines() if ln.strip()]
    in_headline = False
    in_purpose = False
    year: int | None = None

    for line in lines:
        upper = line.upper()
        if "WATER ABSTRACTION, CONSUMPTION AND DISCHARGE" in upper:
            in_headline, in_purpose = True, False
            continue
        if "WATER USE BY PURPOSE" in upper:
            in_headline, in_purpose = False, True
            continue
        if any(stop in upper for stop in STOP_HEADINGS):
            in_headline = in_purpose = False
            continue
        if not (in_headline or in_purpose):
            continue
        # A bare four-digit year heads each block of the by-purpose table.
        bare = line.strip()
        if re.fullmatch(r"20\d{2}", bare):
            year = int(bare)
            continue

        name = row_name(line)
        if name is None:
            continue
        feature_id = NAME_TO_FEATURE[name]
        values = numbers_in(line)

        if in_headline:
            # Headline table: 4 measures x 3 years = 12 figures.
            if len(values) < 12:
                unmatched.append(f"headline row '{name}' had {len(values)} numbers, expected 12")
                continue
            values = values[:12]
            for block, metric in enumerate(HEADLINE_METRICS):
                for offset, y in enumerate(HEADLINE_YEARS):
                    rows.append({
                        "feature_id": feature_id,
                        "metric": metric,
                        "timestamp": f"{y}-12-31",
                        "value": f"{values[block * 3 + offset]:.4f}",
                        "unit": "mln m3",
                        "source_id": SOURCE_ID,
                        "status": "official",
                    })
        else:
            if year is None:
                continue
            if len(values) < 4:
                unmatched.append(f"purpose row '{name}' ({year}) had {len(values)} numbers")
                continue
            for index, (metric, _label) in enumerate(PURPOSE_METRICS):
                rows.append({
                    "feature_id": feature_id,
                    "metric": metric,
                    "timestamp": f"{year}-12-31",
                    "value": f"{values[index]:.4f}",
                    "unit": "mln m3",
                    "source_id": SOURCE_ID,
                    "status": "official",
                })

    return rows, unmatched


def build_metrics() -> list[dict[str, Any]]:
    return [
        {
            "key": "water_abstraction_mcm",
            "label": "Water abstracted",
            "unit": "mln m3",
            "description": (
                "Official total water taken from surface and groundwater in this "
                "marz in a year. Abstraction is what was removed; consumption is "
                "what was actually used, and the difference is transit loss."
            ),
            "higher_is_better": None,
        },
        {
            "key": "water_consumption_mcm",
            "label": "Water used",
            "unit": "mln m3",
            "description": "Official total water used in this marz in a year.",
            "higher_is_better": None,
        },
        {
            "key": "water_transit_loss_mcm",
            "label": "Loss during transit",
            "unit": "mln m3",
            "description": (
                "Official water lost between abstraction and use — leakage and "
                "conveyance losses. A large share here points at infrastructure, "
                "not at demand."
            ),
            "higher_is_better": False,
        },
        {
            "key": "wastewater_discharge_mcm",
            "label": "Wastewater discharged",
            "unit": "mln m3",
            "description": "Official volume of wastewater discharged in this marz.",
            "higher_is_better": False,
        },
        {
            "key": "water_use_drinking_mcm",
            "label": "Water used for drinking and domestic supply",
            "unit": "mln m3",
            "description": "Official share of use going to drinking and household supply.",
            "higher_is_better": None,
        },
        {
            "key": "water_use_industry_mcm",
            "label": "Water used by industry, communal services and building",
            "unit": "mln m3",
            "description": "Official share of use going to industry, communal services and construction.",
            "higher_is_better": None,
        },
        {
            "key": "water_use_agriculture_mcm",
            "label": "Water used for agriculture, fish breeding and forestry",
            "unit": "mln m3",
            "description": (
                "Official share of use going to irrigation, fish breeding and "
                "forestry. This is about 87% of Armenia's water use and is very "
                "unevenly spread — it dominates any regional comparison, and a "
                "regional analysis that omits it will rank the wrong places."
            ),
            "higher_is_better": None,
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    print(f"[armstat] {LANDING}")
    payload = fetch_pdf(args.force)
    reader = PdfReader(io.BytesIO(payload))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    print(f"  {len(reader.pages)} pages")

    rows, unmatched = parse(text)
    if unmatched:
        print(f"  ! {len(unmatched)} row(s) not parsed:")
        for note in unmatched[:8]:
            print(f"      {note}")
    if not rows:
        raise SystemExit(
            "No rows extracted — the Armstat chapter layout has changed. "
            "Inspect the cached PDF under $OPENWATER_DATA_ROOT/raw before trusting this."
        )

    # The headline and by-purpose tables both publish total consumption. Keep
    # one row per feature/metric/year; a clash means the two disagree, which
    # would be a parsing error worth seeing.
    seen: dict[tuple[str, str, str], str] = {}
    unique: list[dict[str, Any]] = []
    conflicts = 0
    for row in rows:
        key = (row["feature_id"], row["metric"], row["timestamp"])
        if key in seen:
            if abs(float(seen[key]) - float(row["value"])) > 0.05:
                conflicts += 1
                print(f"  ! {key[0]} {key[1]} {key[2][:4]}: "
                      f"{seen[key]} vs {row['value']} — tables disagree")
            continue
        seen[key] = row["value"]
        unique.append(row)
    if conflicts:
        print(f"  ! {conflicts} disagreement(s) between the two tables, first value kept")

    output = SEED / "observations_armstat.csv"
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "feature_id", "metric", "timestamp", "value", "unit", "source_id", "status",
        ])
        writer.writeheader()
        writer.writerows(sorted(unique, key=lambda r: (r["metric"], r["timestamp"], r["feature_id"])))

    by_metric: dict[str, int] = {}
    for row in unique:
        by_metric[row["metric"]] = by_metric.get(row["metric"], 0) + 1
    print(f"\n  extracted {len(unique)} official rows:")
    for metric, count in sorted(by_metric.items()):
        print(f"    {metric:32s} {count:4d}")
    print(f"  wrote {output.relative_to(REPO_ROOT)}")

    source = {
        "id": SOURCE_ID,
        "name": "Armstat — water abstraction, use and discharge by marz",
        "organization": "Statistical Committee of the Republic of Armenia",
        "url": LANDING,
        "retrieved_at": date.today().isoformat(),
        "status": "official",
        "license": "Public sector information, Republic of Armenia",
        "notes": (
            "Official national statistics, per marz, from 'Marzes of the Republic "
            "of Armenia and Yerevan city in figures, 2024', NATURE SPHERE chapter. "
            "Abstraction, consumption, transit losses and wastewater discharge run "
            "2021-2023; the split by purpose runs 2019-2023. Units are million "
            "cubic metres. This is REPORTED use, collected from water users by the "
            "statistical committee — not metered abstraction, and not the same as "
            "the licensed volumes in the State Water Cadastre's permits. "
            "Abstraction exceeds consumption because water is lost in transit, so "
            "the two must not be used interchangeably. Yerevan is reported as a "
            "city alongside the ten marzes. Extracted from the published PDF "
            "tables into rows; the agent reads the rows, never the document."
        ),
    }
    sources_path = SEED / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else []
    sources = [s for s in sources if s["id"] != SOURCE_ID]
    sources.append(source)
    sources_path.write_text(json.dumps(sources, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  registered {SOURCE_ID} (status: official) in sources.json")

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
