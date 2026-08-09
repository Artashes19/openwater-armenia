"""Permit loading, deterministic queries, scraper parsing and shipped data."""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

from openwater.datastore import DataStore
from openwater.grounding import build_operation_record, validate_claims
from openwater.tools import permits


def _load_script_module(filename: str):
    path = Path(__file__).resolve().parents[1] / "scripts" / filename
    module_name = f"openwater_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_datastore_keeps_permits_separate_and_preserves_identifiers(store: DataStore):
    assert len(store.permits) == 3
    assert "permit:test-a" not in set(store.observations["feature_id"])
    permit = store.permit("permit:test-a")
    assert permit is not None
    assert permit.permit_number == "0042"
    assert permit.permitted_discharge_m3_year is None
    assert permit.location_precision == "text_only"


def test_search_filters_and_active_date(store: DataStore):
    result = permits.search_permits(
        store, purpose_query="irrig", resource_type_query="surface", active_on="2026-06-01"
    )
    assert result["count"] == 1
    assert result["permits"][0]["id"] == "permit:test-b"
    assert result["source_ids"] == ["src-test-permits"]


def test_search_reports_invalid_dates(store: DataStore):
    result = permits.search_permits(store, active_on="June 2026")
    assert "error" in result
    assert "YYYY-MM-DD" in result["error"]


def test_summary_distinguishes_rows_numbers_and_missing_values(store: DataStore):
    result = permits.summarize_permits(store, group_by="purpose")
    assert result["permit_row_count"] == 3
    assert result["distinct_permit_numbers"] == 2
    assert result["total_permitted_abstraction_m3_year"] == 3000
    assert result["rows_without_permitted_abstraction"] == 1
    assert result["total_permitted_discharge_m3_year"] == 500
    assert result["rows_without_permitted_discharge"] == 2
    ranked = [group for group in result["groups"] if group["rank_by_permitted_abstraction"]]
    assert [group["rank_by_permitted_abstraction"] for group in ranked] == [1, 2]
    assert ranked[0]["total_permitted_abstraction_m3_year"] >= (
        ranked[1]["total_permitted_abstraction_m3_year"]
    )
    assert any("licensed" in note.lower() and "not actual" in note.lower()
               for note in result["notes"])


def test_permit_totals_are_claimable_and_identifiers_are_supported(store: DataStore):
    result = permits.summarize_permits(
        store, group_by="purpose", active_on="2026-06-01"
    )
    record = build_operation_record("op-1", "summarize_permits", {}, result, 0.5)
    total = next(fact for fact in record.facts if fact.statistic == "licensed_total"
                 and fact.metric == "permitted_abstraction_m3_year")
    assert total.value == 3000
    assert total.unit == "m3/year"
    assert total.date == "2026-06-01"
    assert len(total.record_ids) == 2
    rank = next(fact for fact in record.facts if fact.statistic == "group_rank")
    assert rank.value == 1
    assert rank.unit == "rank"

    search = permits.search_permits(store, holder_query="Alpha", limit=2)
    search_record = build_operation_record("op-2", "search_permits", {}, search, 0.5)
    answer = "Permit 0042 is present."
    claims, summary, warnings = validate_claims([], [search_record], answer)
    assert claims == []
    assert summary.unclaimed_numbers == []
    assert warnings == []


def test_telerik_page_parser_extracts_grid_and_pager():
    fetch = _load_script_module("fetch_permits.py")
    cells = ["expand"] + [f"value-{index}" for index in range(16)]
    row = "<tr class='rgAltRow'>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"
    html = (
        '<input type="hidden" name="__VIEWSTATE" value="state">'
        '<input type="submit" name="RadGrid1$ctl00$ctl03$ctl01$ctl10" title="Next Page">'
        '<a class="rgCurrentPage"><span>2</span></a>'
        + row
        + r'<script>{\"PageCount\":105}</script>'
    )
    parsed = fetch.parse_page(html)
    assert parsed.current_page == 2
    assert parsed.page_count == 105
    assert parsed.form_inputs["__VIEWSTATE"] == "state"
    assert parsed.next_page_button.endswith("ctl10")
    assert parsed.rows == [[f"value-{index}" for index in range(16)]]


def test_normalizer_filters_on_intake_not_use_location():
    fetch = _load_script_module("fetch_permits.py")

    def raw(intake: str, use: str, number: str) -> list[str]:
        return [
            "Holder", number, "New", "01/01/2025", "01/01/2028", "Hrazdan",
            "Well", "Groundwater", intake, use, "Industrial", "1.5", "2.0",
            "Collector", "0.25", "0.1",
        ]

    records, stats = fetch.normalize_rows([
        raw("Երևան Շենգավիթ", "Երևան", "001"),
        raw("Արարատ Մասիս", "Երևան", "002"),
    ])
    assert len(records) == 1
    assert records[0]["permit_number"] == "001"
    assert records[0]["permitted_abstraction_m3_year"] == 1500
    assert records[0]["location_precision"] == "text_only"
    assert stats["yerevan_use_only_rows"] == 1


def test_committed_yerevan_snapshot_is_auditable(seed_store: DataStore):
    assert len(seed_store.permits) == 79
    assert len({permit.id for permit in seed_store.permits.values()}) == 79
    source = seed_store.source("src-swcadastre-permits")
    assert source is not None and source.status == "official"
    assert source.retrieved_at == date(2026, 8, 8)
    for permit in seed_store.permits.values():
        assert permit.source_id == source.id
        assert permit.status == "official"
        assert permit.location_precision == "text_only"
        location = permit.intake_location.casefold()
        assert "երևան" in location or "երեւան" in location
        assert permit.permitted_abstraction_m3_year is None or permit.permitted_abstraction_m3_year >= 0


def test_holder_matcher_cleans_names_and_excludes_people():
    geocode = _load_script_module("geocode_permit_holders.py")
    assert geocode.clean_holder_name("«Example Canal»(ՍՊԸ)") == "Example Canal"
    assert geocode.holder_is_company("«Example»(ՍՊԸ)")
    assert not geocode.holder_is_company("Գևորգ Նալբանդյան(Ֆիզ․ ԱՆՁ)")


def test_holder_matcher_handles_cross_script_names_and_rejects_weak_locations():
    geocode = _load_script_module("geocode_permit_holders.py")
    company = {
        "name": "Megerian Carpet", "display_name": "Megerian Carpet, Shengavit, Yerevan",
        "category": "office", "type": "company", "address": {"district": "Շենգավիթ"},
    }
    assert geocode.similarity(["Մեգերյան Կարպետ"], company) >= 0.72
    selected, _ = geocode.choose_candidate(
        ["Մեգերյան Կարպետ"], ["Շենգավիթ"], [company]
    )
    assert selected is not None

    retail = {**company, "category": "shop", "type": "confectionery"}
    selected, reason = geocode.choose_candidate(
        ["Մեգերյան Կարպետ"], ["Շենգավիթ"], [retail]
    )
    assert selected is None and "non-retail" in reason

    selected, reason = geocode.choose_candidate(
        ["Մեգերյան Կարպետ"], ["Ավան"], [company]
    )
    assert selected is None and "outside" in reason


def test_committed_holder_candidates_are_auditable(seed_store: DataStore):
    candidates = seed_store.by_layer["permit_locations"]
    assert len(candidates) == 12
    linked_permits = {
        permit_id
        for candidate in candidates
        for permit_id in candidate.properties["permit_ids"]
    }
    assert len(linked_permits) == 14
    assert linked_permits < set(seed_store.permits)

    source = seed_store.source("src-osm-permit-holder-locations")
    assert source is not None
    assert source.status == "secondary"
    assert source.license == "Open Database License (ODbL)"

    for candidate in candidates:
        longitude, latitude = candidate.geometry["coordinates"]
        assert 44.35 <= longitude <= 44.65
        assert 40.05 <= latitude <= 40.30
        assert candidate.kind == "permit_location"
        assert candidate.source_id == source.id
        assert candidate.properties["location_basis"] == "company_or_facility_name_match"
        assert "not a verified water intake" in candidate.properties["represents"]
        assert "well" in candidate.properties["warning"].lower()
        assert all(permit_id in seed_store.permits
                   for permit_id in candidate.properties["permit_ids"])
        assert "ՖԻԶ" not in candidate.properties["holder_name"].upper()


def test_permit_search_links_only_the_matched_holder_candidates(seed_store: DataStore):
    result = permits.search_permits(seed_store, holder_query="Գրանդ Քենդի")
    assert result["count"] == 1
    assert len(result["candidate_location_feature_ids"]) == 1
    assert result["candidate_location_source_ids"] == [
        "src-osm-permit-holder-locations"
    ]
    assert result["permits"][0]["candidate_location_feature_ids"] == (
        result["candidate_location_feature_ids"]
    )
