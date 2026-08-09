#!/usr/bin/env python3
"""Find candidate company/facility points for Yerevan permit holders.

The permit register contains no coordinates. This script performs a small,
one-time name match against OpenStreetMap's Nominatim search service and writes
an auditable candidate report. A matched point represents a named company or
facility, NOT a verified well, intake, discharge outlet or permit location.

The public Nominatim instance permits small one-time bulk jobs only when they
are single-threaded, stay below one request per second, identify the caller and
cache results. This script enforces a 1.1 second minimum delay and stores every
response under ``$OPENWATER_DATA_ROOT/raw/permit_holder_geocoding_<date>/``.
It is an offline refresh step, never a runtime geocoding service.

Source policy: https://operations.osmfoundation.org/policies/nominatim/
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import time
import unicodedata
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED = REPO_ROOT / "data" / "seed"
DATA_ROOT = Path(os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))).expanduser()
RAW = DATA_ROOT / "raw"

NOMINATIM_URL = os.environ.get(
    "OPENWATER_NOMINATIM_URL", "https://nominatim.openstreetmap.org/search"
)
USER_AGENT = (
    "OpenWater-Armenia/0.1 permit-holder-research "
    "(https://github.com/Artashes19/openwater-armenia)"
)
MIN_DELAY_SECONDS = 1.1
YEREVAN_VIEWBOX = "44.35,40.30,44.65,40.05"

PHYSICAL_PERSON_MARKERS = ("ՖԻԶ", "ԱՆՁ")
LEGAL_FORM_RE = re.compile(
    r"\((?:ՍՊԸ|ՓԲԸ|ԲԲԸ|ՀՈԱԿ|ՊՈԱԿ|ՋՕԸ|ԱԿ|ՀԻՄՆԱԴՐԱՄ|ՄԱՍՆԱՃՅՈՒՂ|ՊԵՏԱԿԱՆ ՀԻՄՆԱՐԿ)[^)]*\)",
    re.IGNORECASE,
)
PUNCT_RE = re.compile(r"[^\w]+", re.UNICODE)

DISTRICTS = {
    "Աջափնյակ", "Ավան", "Արաբկիր", "Դավթաշեն", "Էրեբունի", "Կենտրոն",
    "Մալաթիա-Սեբաստիա", "Նոր Նորք", "Նորք-Մարաշ", "Նուբարաշեն",
    "Շենգավիթ", "Քանաքեռ-Զեյթուն",
}

# These are plausible organization/facility features. Retail branches are
# deliberately excluded because a shop with the holder's name is weak evidence
# for the site of a licensed abstraction.
FACILITY_TYPES = {
    "aerodrome", "airport", "arts_centre", "attraction", "brewery",
    "college", "commercial", "company", "factory", "government", "hospital",
    "head_office", "industrial", "museum", "office", "recycling", "research_institute",
    "school", "sports_centre", "stadium", "theatre", "university",
    "wastewater_plant", "water_works", "works", "zoo",
}
RETAIL_TYPES = {
    "bakery", "cafe", "clothes", "confectionery", "convenience", "department_store",
    "fast_food", "kiosk", "mall", "restaurant", "shop", "supermarket",
}

REPORT_COLUMNS = [
    "holder_name", "query_name", "permit_row_count", "permit_ids",
    "intake_districts", "status", "reason", "score", "name_similarity",
    "district_match", "candidate_name", "candidate_type", "display_name",
    "latitude", "longitude", "osm_type", "osm_id", "source_url",
    "location_basis", "represents",
]
LOCATION_SOURCE_ID = "src-osm-permit-holder-locations"

# Alternate public names used only when the cadastre spelling returns no usable
# OSM feature. These do not contain coordinates. Grand Candy's address-specific
# query is corroborated by the company's own contact page.
QUERY_ALIASES: dict[str, list[str]] = {
    "Գաֆէսճեան թանգարան հիմնադրամ": ["Cafesjian Center for the Arts"],
    "Գրանդ Քենդի": ["Grand Candy", "Grand Candy Hrant Vardanyan 33"],
    "Մեգերյան Կարպետ": ["Megerian Carpet"],
    "ՀՀ Ազգային ժողով": ["Ազգային ժողով"],
    "ՀՖՖ Տեխնիկական կենտրոն - ակադեմիա": ["Ֆուտբոլի ակադեմիա"],
}


def clean_holder_name(holder: str) -> str:
    """Remove legal-form noise while retaining the recognizable organization name."""
    # Keep suffixes such as a canal, hydropost or airport name: they often make
    # a generic legal-entity name geographically useful. Only the legal form is
    # noise. Some cadastre quotes are unbalanced, so stripping quote glyphs is
    # safer than extracting only the first quoted substring.
    base = LEGAL_FORM_RE.sub("", holder)
    base = re.sub(r"(?<!\w)(?:ՀՁ|ԱՍ)(?!\w)", " ", base)
    base = base.replace("«", " ").replace("»", " ").replace("․", " ")
    return " ".join(base.split()).strip(" \"")


ARMENIAN_TO_LATIN = str.maketrans({
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e", "զ": "z",
    "է": "e", "ը": "y", "թ": "t", "ժ": "zh", "ի": "i", "լ": "l",
    "խ": "kh", "ծ": "ts", "կ": "k", "հ": "h", "ձ": "dz", "ղ": "gh",
    "ճ": "ch", "մ": "m", "յ": "y", "ն": "n", "շ": "sh", "ո": "o",
    "չ": "ch", "պ": "p", "ջ": "j", "ռ": "r", "ս": "s", "վ": "v",
    "տ": "t", "ր": "r", "ց": "ts", "ւ": "v", "փ": "p", "ք": "k",
    "օ": "o", "ֆ": "f", "և": "ev",
})


def transliterate(value: str) -> str:
    return value.translate(ARMENIAN_TO_LATIN)


def normalize_name(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold().replace("եւ", "և")
    folded = LEGAL_FORM_RE.sub(" ", folded)
    return " ".join(PUNCT_RE.sub(" ", folded).split())


def holder_is_company(holder: str) -> bool:
    upper = holder.upper()
    return not all(marker in upper for marker in PHYSICAL_PERSON_MARKERS)


def intake_districts(rows: list[dict[str, str]]) -> list[str]:
    found = {
        district
        for row in rows
        for district in DISTRICTS
        if district.casefold() in row["intake_location"].casefold()
    }
    return sorted(found)


def candidate_names(candidate: dict[str, Any]) -> list[str]:
    values = [candidate.get("name"), candidate.get("display_name")]
    namedetails = candidate.get("namedetails") or {}
    values.extend(namedetails.values() if isinstance(namedetails, dict) else [])
    return [str(value) for value in values if value]


def similarity(query_names: list[str], candidate: dict[str, Any]) -> float:
    normalized_queries = {normalize_name(value) for value in query_names}
    queries = normalized_queries | {transliterate(value) for value in normalized_queries}
    best = 0.0
    for raw_name in candidate_names(candidate):
        name = normalize_name(raw_name)
        names = {name, transliterate(name)}
        for query_variant in queries:
            for name_variant in names:
                if not query_variant or not name_variant:
                    continue
                if query_variant == name_variant:
                    score = 1.0
                elif len(query_variant) >= 5 and (
                    query_variant in name_variant or name_variant in query_variant
                ):
                    score = min(len(query_variant), len(name_variant)) / max(
                        len(query_variant), len(name_variant)
                    )
                    score = max(score, 0.82)
                else:
                    score = SequenceMatcher(None, query_variant, name_variant).ratio()
                best = max(best, score)
    return round(best, 4)


def candidate_type(candidate: dict[str, Any]) -> str:
    category = str(candidate.get("category") or candidate.get("class") or "").casefold()
    kind = str(candidate.get("type") or "").casefold()
    return f"{category}/{kind}".strip("/")


def score_candidate(
    query_names: list[str],
    districts: list[str],
    candidate: dict[str, Any],
) -> dict[str, Any]:
    name_score = similarity(query_names, candidate)
    address_text = " ".join(
        [str(candidate.get("display_name") or "")]
        + [str(value) for value in (candidate.get("address") or {}).values()]
    ).casefold()
    matched_districts = [d for d in districts if d.casefold() in address_text]
    kind = str(candidate.get("type") or "").casefold()
    category = str(candidate.get("category") or candidate.get("class") or "").casefold()
    facility = kind in FACILITY_TYPES or category in FACILITY_TYPES
    retail = kind in RETAIL_TYPES or category in RETAIL_TYPES
    score = name_score + (0.12 if matched_districts else 0.0) + (0.08 if facility else 0.0)
    if retail:
        score -= 0.2
    return {
        "candidate": candidate,
        "name_similarity": name_score,
        "matched_districts": matched_districts,
        "facility": facility,
        "retail": retail,
        "score": round(score, 4),
    }


def choose_candidate(
    query_names: list[str],
    districts: list[str],
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str]:
    ranked = sorted(
        (score_candidate(query_names, districts, item) for item in candidates),
        key=lambda item: item["score"],
        reverse=True,
    )
    defensible = [
        item for item in ranked
        if item["facility"] and not item["retail"] and item["name_similarity"] >= 0.72
    ]
    if not defensible:
        return None, "no non-retail facility candidate with a strong name match"
    best = defensible[0]
    if districts and not best["matched_districts"]:
        return None, "best facility candidate is outside the permit intake district"
    if len(defensible) > 1 and best["score"] - defensible[1]["score"] < 0.05:
        return None, "multiple similarly scored facility candidates"
    return best, "strong name match to a non-retail facility in the intake district"


def read_permits() -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    with (SEED / "permits_yerevan.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            grouped[row["holder_name"]].append(row)
    return dict(grouped)


def _optional_sum(rows: list[dict[str, str]], key: str) -> float | None:
    values = [float(row[key]) for row in rows if row.get(key)]
    return round(sum(values), 4) if values else None


def build_location_features(
    report_rows: list[dict[str, Any]],
    permits: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    """Build map candidates without implying that they are intake points."""
    features = []
    for match in report_rows:
        if match["status"] != "matched":
            continue
        holder = str(match["holder_name"])
        holder_permits = permits[holder]
        osm_identity = f"{match['osm_type']}:{match['osm_id']}"
        feature_id = "permit-holder-location:" + hashlib.sha256(
            f"{holder}\x1f{osm_identity}".encode("utf-8")
        ).hexdigest()[:16]
        point_precision = (
            "named_feature_point" if match["osm_type"] == "node"
            else "named_feature_centroid"
        )
        features.append({
            "type": "Feature",
            "id": feature_id,
            "geometry": {
                "type": "Point",
                "coordinates": [float(match["longitude"]), float(match["latitude"])],
            },
            "properties": {
                "id": feature_id,
                "kind": "permit_location",
                "layer": "permit_locations",
                "name": f"{holder} — candidate facility",
                "name_hy": holder,
                "holder_name": holder,
                "permit_ids": [row["permit_id"] for row in holder_permits],
                "permit_numbers": sorted({row["permit_number"] for row in holder_permits}),
                "permit_row_count": len(holder_permits),
                "intake_locations_text": sorted({row["intake_location"] for row in holder_permits}),
                "purposes": sorted({row["purpose"] for row in holder_permits}),
                "total_permitted_abstraction_m3_year": _optional_sum(
                    holder_permits, "permitted_abstraction_m3_year"
                ),
                "total_permitted_discharge_m3_year": _optional_sum(
                    holder_permits, "permitted_discharge_m3_year"
                ),
                "location_precision": point_precision,
                "location_basis": "company_or_facility_name_match",
                "represents": "candidate company/facility location; not a verified water intake",
                "warning": (
                    "Do not interpret this point as the location of a well, intake, "
                    "discharge outlet or actual water use."
                ),
                "match_score": float(match["score"]),
                "name_similarity": float(match["name_similarity"]),
                "district_match": match["district_match"],
                "candidate_name": match["candidate_name"],
                "candidate_type": match["candidate_type"],
                "candidate_address": match["display_name"],
                "osm_type": match["osm_type"],
                "osm_id": int(match["osm_id"]),
                "osm_url": match["source_url"],
                "permit_source_id": "src-swcadastre-permits",
                "source_id": LOCATION_SOURCE_ID,
            },
        })
    features.sort(key=lambda feature: feature["properties"]["holder_name"])
    return {"type": "FeatureCollection", "features": features}


def update_source_catalog() -> None:
    path = SEED / "sources.json"
    sources = json.loads(path.read_text(encoding="utf-8"))
    sources = [source for source in sources if source.get("id") != LOCATION_SOURCE_ID]
    sources.append({
        "id": LOCATION_SOURCE_ID,
        "name": "OpenStreetMap permit-holder location candidates via Nominatim",
        "organization": "OpenStreetMap contributors",
        "url": "https://www.openstreetmap.org/",
        "retrieved_at": date.today().isoformat(),
        "status": "secondary",
        "license": "Open Database License (ODbL)",
        "notes": (
            "Named company or facility matches for a subset of Yerevan permit holders. "
            "Points are not verified wells, abstraction sites or discharge outlets; "
            "unmatched and ambiguous holders are withheld."
        ),
    })
    path.write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def write_seed_locations(
    report_rows: list[dict[str, Any]],
    permits: dict[str, list[dict[str, str]]],
) -> Path:
    collection = build_location_features(report_rows, permits)
    path = SEED / "permit_locations.geojson"
    path.write_text(
        json.dumps(collection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    update_source_catalog()
    return path


def fetch_candidates(
    session: requests.Session,
    query_name: str,
) -> list[dict[str, Any]]:
    response = session.get(
        NOMINATIM_URL,
        params={
            "q": f"{query_name}, Երևան, Հայաստան",
            "format": "jsonv2",
            "addressdetails": 1,
            "namedetails": 1,
            "limit": 10,
            "countrycodes": "am",
            "viewbox": YEREVAN_VIEWBOX,
            "bounded": 1,
        },
        timeout=60,
    )
    response.raise_for_status()
    payload = response.json()
    return payload if isinstance(payload, list) else []


def report_row(
    holder: str,
    rows: list[dict[str, str]],
    query_name: str,
    selected: dict[str, Any] | None,
    reason: str,
) -> dict[str, Any]:
    base = {
        "holder_name": holder,
        "query_name": query_name,
        "permit_row_count": len(rows),
        "permit_ids": "|".join(row["permit_id"] for row in rows),
        "intake_districts": "|".join(intake_districts(rows)),
        "status": "matched" if selected else "unmatched",
        "reason": reason,
        "score": "",
        "name_similarity": "",
        "district_match": "",
        "candidate_name": "",
        "candidate_type": "",
        "display_name": "",
        "latitude": "",
        "longitude": "",
        "osm_type": "",
        "osm_id": "",
        "source_url": "",
        "location_basis": "company_or_facility_name_match",
        "represents": "candidate company/facility location; not a verified water intake",
    }
    if selected is None:
        return base
    candidate = selected["candidate"]
    osm_type, osm_id = candidate.get("osm_type"), candidate.get("osm_id")
    base.update({
        "score": selected["score"],
        "name_similarity": selected["name_similarity"],
        "district_match": "|".join(selected["matched_districts"]),
        "candidate_name": candidate.get("name") or "",
        "candidate_type": candidate_type(candidate),
        "display_name": candidate.get("display_name") or "",
        "latitude": candidate.get("lat") or "",
        "longitude": candidate.get("lon") or "",
        "osm_type": osm_type or "",
        "osm_id": osm_id or "",
        "source_url": (
            f"https://www.openstreetmap.org/{osm_type}/{osm_id}"
            if osm_type in {"node", "way", "relation"} and osm_id else ""
        ),
    })
    return base


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Refetch cached holder queries.")
    parser.add_argument(
        "--write-seed", action="store_true",
        help="Write accepted candidates to data/seed/permit_locations.geojson.",
    )
    parser.add_argument(
        "--delay", type=float, default=MIN_DELAY_SECONDS,
        help="Seconds between Nominatim requests; values below 1.1 are rejected.",
    )
    args = parser.parse_args()
    if args.delay < MIN_DELAY_SECONDS:
        parser.error(f"--delay must be at least {MIN_DELAY_SECONDS} seconds")

    snapshot = RAW / f"permit_holder_geocoding_{date.today().isoformat()}"
    snapshot.mkdir(parents=True, exist_ok=True)
    cache_path = snapshot / "nominatim_responses.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}

    permits = read_permits()
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Referer": "https://github.com/Artashes19/openwater-armenia"})
    rows_out: list[dict[str, Any]] = []
    fetched = 0

    for holder, rows in sorted(permits.items()):
        query_name = clean_holder_name(holder)
        query_names = [query_name, *QUERY_ALIASES.get(query_name, [])]
        if not holder_is_company(holder):
            rows_out.append(report_row(
                holder, rows, query_name, None,
                "physical person excluded from external company-name matching",
            ))
            continue

        for query in query_names:
            if query not in cache or args.force:
                if fetched:
                    time.sleep(args.delay)
                cache[query] = fetch_candidates(session, query)
                cache_path.write_text(
                    json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                fetched += 1
                print(
                    f"  fetched {fetched:2}: {query} ({len(cache[query])} candidates)",
                    flush=True,
                )

        districts = intake_districts(rows)
        combined = {
            str(candidate.get("place_id")): candidate
            for query in query_names
            for candidate in cache[query]
        }
        selected, reason = choose_candidate(query_names, districts, list(combined.values()))
        rows_out.append(report_row(
            holder, rows, "|".join(query_names), selected, reason
        ))

    report_path = snapshot / "candidate_report.csv"
    with report_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows_out)

    matched = [row for row in rows_out if row["status"] == "matched"]
    manifest = {
        "generated_at": date.today().isoformat(),
        "source": NOMINATIM_URL,
        "source_policy": "https://operations.osmfoundation.org/policies/nominatim/",
        "source_license": "OpenStreetMap contributors, ODbL",
        "holder_count": len(rows_out),
        "physical_people_excluded": sum(
            row["reason"].startswith("physical person") for row in rows_out
        ),
        "matched_holder_count": len(matched),
        "matched_permit_row_count": sum(int(row["permit_row_count"]) for row in matched),
        "unmatched_holder_count": len(rows_out) - len(matched),
        "report": str(report_path),
        "warning": (
            "Matches are candidate company/facility locations, not verified water intakes, "
            "wells or discharge outlets."
        ),
    }
    (snapshot / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.write_seed:
        seed_path = write_seed_locations(rows_out, permits)
        manifest["seed_output"] = str(seed_path)
        (snapshot / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"  wrote {seed_path} ({len(matched)} candidate holder locations)")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
