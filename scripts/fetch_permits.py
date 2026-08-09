#!/usr/bin/env python3
"""Fetch and normalize Yerevan water-use permits from the State Water Cadastre.

Source: http://swcadastre.env.am/WaterIntakeDischarge.aspx

The source is an ASP.NET Web Forms page containing a paginated Telerik RadGrid.
Each response carries new VIEWSTATE fields, so pagination must happen through a
single requests.Session and each POST must carry the hidden fields returned by
the previous page. Raw HTML pages and a manifest are retained under
``$OPENWATER_DATA_ROOT/raw/swcadastre_permits_<date>/``.

Permits are licences, not measurements. They are written to
``data/seed/permits_yerevan.csv`` as first-class records and are never mixed
into observations*.csv. In particular, ``permitted_abstraction_m3_year`` is a
licensed maximum; it must never be described as actual consumption or use.

The cadastre provides free-text locations, not coordinates. This stage keeps
``location_precision=text_only`` rather than inventing map points. A later,
separately audited geocoding stage can add geometry without changing the raw
permit record.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

PERMITS_URL = "http://swcadastre.env.am/WaterIntakeDischarge.aspx"
SOURCE_ID = "src-swcadastre-permits"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) openwater-armenia/0.1"

GRID_COLUMNS = [
    "holder_name",
    "permit_number",
    "permit_type",
    "valid_from",
    "valid_to",
    "basin",
    "intake_resource_name",
    "intake_resource_type",
    "intake_location",
    "use_location",
    "purpose",
    "permitted_abstraction_thousand_m3_year",
    "permitted_abstraction_l_s",
    "discharge_resource_name",
    "permitted_discharge_thousand_m3_year",
    "permitted_discharge_l_s",
]

OUTPUT_COLUMNS = [
    "permit_id",
    "permit_number",
    "holder_name",
    "permit_type",
    "valid_from",
    "valid_to",
    "basin",
    "intake_resource_name",
    "intake_resource_type",
    "intake_location",
    "use_location",
    "purpose",
    "permitted_abstraction_m3_year",
    "permitted_abstraction_l_s",
    "discharge_resource_name",
    "permitted_discharge_m3_year",
    "permitted_discharge_l_s",
    "location_precision",
    "source_id",
    "status",
    "retrieved_at",
]


def _clean(value: Any) -> str:
    return " ".join(str(value or "").replace("\xa0", " ").split())


def _number(value: Any) -> float | None:
    text = _clean(value).replace(",", "")
    if text in {"", "-", "—", "nan"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _iso_date(value: Any) -> str:
    text = _clean(value)
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _is_yerevan(value: Any) -> bool:
    text = _clean(value).casefold()
    return "երևան" in text or "երեւան" in text or "yerevan" in text


@dataclass
class PermitPage:
    rows: list[list[str]] = field(default_factory=list)
    form_inputs: dict[str, str] = field(default_factory=dict)
    current_page: int = 1
    page_count: int = 1
    next_page_button: str = ""


class _PermitHTMLParser(HTMLParser):
    """Extract only the RadGrid rows, pager state and postback inputs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self.form_inputs: dict[str, str] = {}
        self.next_page_button = ""
        self._row: list[str] | None = None
        self._cell_parts: list[str] | None = None
        self._current_page_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        classes = set(values.get("class", "").split())

        if tag == "input" and values.get("name"):
            input_type = values.get("type", "text").lower()
            if input_type in {"hidden", "text"}:
                self.form_inputs[values["name"]] = values.get("value", "")
            if input_type == "submit" and values.get("title") == "Next Page":
                self.next_page_button = values["name"]

        if tag == "tr" and ({"rgRow", "rgAltRow"} & classes):
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell_parts = []

        if tag == "a" and "rgCurrentPage" in classes:
            self._current_page_parts = []

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)
        if self._current_page_parts is not None:
            self._current_page_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._row is not None and self._cell_parts is not None:
            self._row.append(_clean(" ".join(self._cell_parts)))
            self._cell_parts = None
        elif tag == "tr" and self._row is not None:
            # The first cell is the expand button; the remaining 16 are data.
            if len(self._row) == len(GRID_COLUMNS) + 1:
                self.rows.append(self._row[1:])
            self._row = None
            self._cell_parts = None


def parse_page(html: str) -> PermitPage:
    parser = _PermitHTMLParser()
    parser.feed(html)

    # Telerik embeds the table-view JSON in a JavaScript string, so quotes may
    # appear either literally or escaped as \" depending on the response path.
    page_count_match = re.search(r'PageCount\\?":(\d+)', html)
    current_match = re.search(
        r'class="rgCurrentPage"[^>]*>\s*<span>(\d+)</span>', html, flags=re.DOTALL
    )
    return PermitPage(
        rows=parser.rows,
        form_inputs=parser.form_inputs,
        current_page=int(current_match.group(1)) if current_match else 1,
        page_count=int(page_count_match.group(1)) if page_count_match else 1,
        next_page_button=parser.next_page_button,
    )


def _request(
    session: requests.Session,
    method: str,
    *,
    data: dict[str, str] | None = None,
    attempts: int = 3,
) -> str:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = session.request(method, PERMITS_URL, data=data, timeout=120)
            response.raise_for_status()
            response.encoding = "utf-8"
            return response.text
        except requests.RequestException as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(2 ** (attempt - 1))
    raise RuntimeError(f"Permit request failed after {attempts} attempts: {last_error}")


def fetch_pages(*, force: bool = False, delay: float = 0.15) -> tuple[list[str], Path]:
    """Fetch every page in sequence, or reuse a complete dated snapshot."""
    snapshot_dir = RAW / f"swcadastre_permits_{date.today().isoformat()}"
    manifest_path = snapshot_dir / "manifest.json"

    if manifest_path.exists() and not force:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = int(manifest.get("page_count", 0))
        cached = [snapshot_dir / f"page_{page:04d}.html" for page in range(1, expected + 1)]
        if expected and all(path.exists() for path in cached):
            print(f"  cached  {expected} permit pages in {snapshot_dir}")
            return [path.read_text(encoding="utf-8") for path in cached], snapshot_dir

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    first_html = _request(session, "GET")
    first_page = parse_page(first_html)
    if not first_page.rows or first_page.page_count < 1:
        raise RuntimeError("The permit grid was not found on the cadastre page.")

    html_pages = [first_html]
    (snapshot_dir / "page_0001.html").write_text(first_html, encoding="utf-8")
    page = first_page
    previous_fingerprint = hashlib.sha256(repr(page.rows).encode()).hexdigest()
    print(f"  page    1/{page.page_count} ({len(page.rows)} rows)")

    for expected_page in range(2, page.page_count + 1):
        if not page.next_page_button:
            raise RuntimeError(f"Page {page.current_page} has no Next Page control.")
        payload = dict(page.form_inputs)
        payload["__EVENTTARGET"] = ""
        payload["__EVENTARGUMENT"] = ""
        payload[page.next_page_button] = " "
        if delay:
            time.sleep(delay)
        page_html = _request(session, "POST", data=payload)
        page = parse_page(page_html)

        if page.current_page != expected_page:
            raise RuntimeError(
                f"Pagination did not advance: expected page {expected_page}, "
                f"received page {page.current_page}."
            )
        fingerprint = hashlib.sha256(repr(page.rows).encode()).hexdigest()
        if fingerprint == previous_fingerprint:
            raise RuntimeError(f"Permit page {expected_page} repeated the previous row set.")
        previous_fingerprint = fingerprint

        html_pages.append(page_html)
        (snapshot_dir / f"page_{expected_page:04d}.html").write_text(
            page_html, encoding="utf-8"
        )
        if expected_page == page.page_count or expected_page % 10 == 0:
            print(f"  page    {expected_page}/{page.page_count} ({len(page.rows)} rows)")

    manifest_path.write_text(
        json.dumps(
            {
                "source_url": PERMITS_URL,
                "retrieved_at": date.today().isoformat(),
                "page_count": len(html_pages),
                "raw_row_count": sum(len(parse_page(item).rows) for item in html_pages),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return html_pages, snapshot_dir


def normalize_rows(raw_rows: Iterable[list[str]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Normalize and select permits whose abstraction location is Yerevan."""
    all_records: list[dict[str, Any]] = []
    rejected_width = 0

    for cells in raw_rows:
        if len(cells) != len(GRID_COLUMNS):
            rejected_width += 1
            continue
        raw = dict(zip(GRID_COLUMNS, cells, strict=True))
        abstraction_thousand = _number(raw["permitted_abstraction_thousand_m3_year"])
        discharge_thousand = _number(raw["permitted_discharge_thousand_m3_year"])

        core = {
            "permit_number": _clean(raw["permit_number"]),
            "holder_name": _clean(raw["holder_name"]),
            "permit_type": _clean(raw["permit_type"]),
            "valid_from": _iso_date(raw["valid_from"]),
            "valid_to": _iso_date(raw["valid_to"]),
            "basin": _clean(raw["basin"]),
            "intake_resource_name": _clean(raw["intake_resource_name"]),
            "intake_resource_type": _clean(raw["intake_resource_type"]),
            "intake_location": _clean(raw["intake_location"]),
            "use_location": _clean(raw["use_location"]),
            "purpose": _clean(raw["purpose"]),
            "permitted_abstraction_m3_year": (
                round(abstraction_thousand * 1000, 4)
                if abstraction_thousand is not None else None
            ),
            "permitted_abstraction_l_s": _number(raw["permitted_abstraction_l_s"]),
            "discharge_resource_name": _clean(raw["discharge_resource_name"]),
            "permitted_discharge_m3_year": (
                round(discharge_thousand * 1000, 4)
                if discharge_thousand is not None else None
            ),
            "permitted_discharge_l_s": _number(raw["permitted_discharge_l_s"]),
            "location_precision": "text_only",
            "source_id": SOURCE_ID,
            "status": "official",
            "retrieved_at": date.today().isoformat(),
        }
        # Retrieval metadata changes when a snapshot is refreshed, but the
        # identity of an otherwise unchanged register row must not. Exclude it
        # from the hash so downstream references remain stable across runs.
        identity = {key: value for key, value in core.items() if key != "retrieved_at"}
        stable_payload = json.dumps(identity, ensure_ascii=False, sort_keys=True, default=str)
        core["permit_id"] = "permit:" + hashlib.sha256(stable_payload.encode()).hexdigest()[:16]
        all_records.append(core)

    # Exact duplicate rows can appear across page boundaries after a source-side
    # update. Keep one and report the duplicate count rather than silently
    # inflating licensed volumes.
    unique = {record["permit_id"]: record for record in all_records}
    all_unique = list(unique.values())
    yerevan_intake = [record for record in all_unique if _is_yerevan(record["intake_location"])]
    yerevan_use_only = [
        record for record in all_unique
        if not _is_yerevan(record["intake_location"]) and _is_yerevan(record["use_location"])
    ]
    stats = {
        "raw_rows": len(all_records),
        "unique_rows": len(all_unique),
        "duplicate_rows": len(all_records) - len(all_unique),
        "rejected_width": rejected_width,
        "yerevan_intake_rows": len(yerevan_intake),
        "yerevan_use_only_rows": len(yerevan_use_only),
    }
    return yerevan_intake, stats


def build_source() -> dict[str, Any]:
    return {
        "id": SOURCE_ID,
        "name": "State Water Cadastre of Armenia — water-use permits",
        "organization": "Ministry of Environment of the Republic of Armenia",
        "url": PERMITS_URL,
        "retrieved_at": date.today().isoformat(),
        "status": "official",
        "license": "Public sector information, Republic of Armenia",
        "notes": (
            "Official water-use permit register. Quantities are licensed maxima, "
            "not actual withdrawals or consumption. The committed subset contains "
            "rows whose abstraction-location text identifies Yerevan. Locations are "
            "free text and have not been converted into map coordinates."
        ),
    }


def update_source_catalog() -> None:
    path = SEED / "sources.json"
    sources = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    sources = [source for source in sources if source.get("id") != SOURCE_ID]
    sources.append(build_source())
    path.write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def write_csv(records: list[dict[str, Any]]) -> Path:
    path = SEED / "permits_yerevan.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=OUTPUT_COLUMNS, lineterminator="\n"
        )
        writer.writeheader()
        for record in sorted(
            records,
            key=lambda item: (
                item["holder_name"], item["permit_number"], item["intake_location"],
                item["purpose"], item["permit_id"],
            ),
        ):
            writer.writerow(record)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Ignore today's raw snapshot.")
    parser.add_argument(
        "--delay", type=float, default=0.15,
        help="Seconds between page requests (default: 0.15).",
    )
    args = parser.parse_args()

    print("State Water Cadastre — Yerevan water-use permits")
    html_pages, snapshot_dir = fetch_pages(force=args.force, delay=max(0, args.delay))
    raw_rows = [row for page_html in html_pages for row in parse_page(page_html).rows]
    records, stats = normalize_rows(raw_rows)
    output = write_csv(records)
    update_source_catalog()

    manifest = json.loads((snapshot_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest.update(stats)
    manifest["output"] = str(output)
    (snapshot_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(f"  wrote   {output} ({len(records)} Yerevan abstraction rows)")
    print(f"  stats   {json.dumps(stats, ensure_ascii=False)}")
    if stats["rejected_width"]:
        raise RuntimeError(f"Rejected {stats['rejected_width']} rows with unexpected widths.")
    if not records:
        raise RuntimeError("No Yerevan abstraction permits were found; source format may have changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
