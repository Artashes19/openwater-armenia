"""Deterministic queries over official water-use permit records."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, Iterable

from ..datastore import DataStore
from ..models import Permit

GROUPABLE = {
    "purpose",
    "intake_resource_type",
    "basin",
    "holder_name",
    "intake_location",
    "permit_type",
}


def _contains(value: str | None, query: str | None) -> bool:
    return not query or query.casefold() in (value or "").casefold()


def _parse_active_on(value: str | None) -> tuple[date | None, str]:
    if not value:
        return None, ""
    try:
        return date.fromisoformat(value), ""
    except ValueError:
        return None, f"Invalid active_on date '{value}'; use YYYY-MM-DD."


def _filter(
    permits: Iterable[Permit],
    *,
    holder_query: str | None = None,
    purpose_query: str | None = None,
    resource_type_query: str | None = None,
    active_on: date | None = None,
) -> list[Permit]:
    result = []
    for permit in permits:
        if not _contains(permit.holder_name, holder_query):
            continue
        if not _contains(permit.purpose, purpose_query):
            continue
        if not _contains(permit.intake_resource_type, resource_type_query):
            continue
        if active_on is not None:
            if permit.valid_from is not None and permit.valid_from > active_on:
                continue
            if permit.valid_to is not None and permit.valid_to < active_on:
                continue
        result.append(permit)
    return result


def _candidate_location_ids(store: DataStore, permit_id: str) -> list[str]:
    return [
        feature.id
        for feature in store.by_layer.get("permit_locations", [])
        if permit_id in (feature.properties.get("permit_ids") or [])
    ]


def _record(store: DataStore, permit: Permit) -> dict[str, Any]:
    record = permit.model_dump(mode="json")
    record["candidate_location_feature_ids"] = _candidate_location_ids(store, permit.id)
    return record


def search_permits(
    store: DataStore,
    *,
    holder_query: str | None = None,
    purpose_query: str | None = None,
    resource_type_query: str | None = None,
    active_on: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Return matching Yerevan permit rows without performing aggregation."""
    active_date, problem = _parse_active_on(active_on)
    if problem:
        return {"operation": "search_permits", "error": problem, "source_ids": []}

    matches = _filter(
        store.permits.values(),
        holder_query=holder_query,
        purpose_query=purpose_query,
        resource_type_query=resource_type_query,
        active_on=active_date,
    )
    matches.sort(key=lambda item: (item.holder_name, item.permit_number, item.id))
    safe_limit = max(1, min(int(limit), 200))
    returned = matches[:safe_limit]
    return {
        "operation": "search_permits",
        "scope": "Yerevan abstraction-location matches",
        "count": len(matches),
        "returned_count": len(returned),
        "truncated": len(matches) > len(returned),
        "active_on": active_date.isoformat() if active_date else None,
        "permits": [_record(store, item) for item in returned],
        "candidate_location_feature_ids": sorted({
            feature_id
            for item in returned
            for feature_id in _candidate_location_ids(store, item.id)
        }),
        "candidate_location_source_ids": sorted({
            feature.source_id
            for feature in store.by_layer.get("permit_locations", [])
            if any(item.id in (feature.properties.get("permit_ids") or []) for item in returned)
        }),
        "record_ids": [item.id for item in returned],
        "source_ids": sorted({item.source_id for item in matches}),
        "notes": [
            "These are licensed permit quantities, not actual withdrawal, consumption or use.",
            "Permit locations remain official free text. Any candidate_location_feature_ids point to named holder/facility matches, not verified wells or intakes.",
            "One permit number may have several rows for distinct resources, purposes or locations.",
        ],
    }


def summarize_permits(
    store: DataStore,
    *,
    group_by: str = "purpose",
    holder_query: str | None = None,
    purpose_query: str | None = None,
    resource_type_query: str | None = None,
    active_on: str | None = None,
) -> dict[str, Any]:
    """Aggregate registered licensed quantities in deterministic code."""
    active_date, problem = _parse_active_on(active_on)
    if problem:
        return {"operation": "summarize_permits", "error": problem, "source_ids": []}
    if group_by not in GROUPABLE:
        return {
            "operation": "summarize_permits",
            "error": f"Unsupported group_by '{group_by}'.",
            "source_ids": [],
        }

    matches = _filter(
        store.permits.values(),
        holder_query=holder_query,
        purpose_query=purpose_query,
        resource_type_query=resource_type_query,
        active_on=active_date,
    )
    grouped: dict[str, list[Permit]] = defaultdict(list)
    for permit in matches:
        grouped[str(getattr(permit, group_by) or "Not available")].append(permit)

    groups = []
    for label, rows in grouped.items():
        abstractions = [
            row.permitted_abstraction_m3_year
            for row in rows if row.permitted_abstraction_m3_year is not None
        ]
        discharges = [
            row.permitted_discharge_m3_year
            for row in rows if row.permitted_discharge_m3_year is not None
        ]
        groups.append({
            "group": label,
            "permit_row_count": len(rows),
            "distinct_permit_numbers": len({row.permit_number for row in rows}),
            "total_permitted_abstraction_m3_year": (
                round(sum(abstractions), 4) if abstractions else None
            ),
            "rows_without_permitted_abstraction": len(rows) - len(abstractions),
            "total_permitted_discharge_m3_year": (
                round(sum(discharges), 4) if discharges else None
            ),
            "rows_without_permitted_discharge": len(rows) - len(discharges),
            "record_ids": [row.id for row in rows],
        })
    groups.sort(
        key=lambda item: (
            item["total_permitted_abstraction_m3_year"] is not None,
            item["total_permitted_abstraction_m3_year"] or 0,
            item["group"],
        ),
        reverse=True,
    )
    for rank, group in enumerate(
        (item for item in groups if item["total_permitted_abstraction_m3_year"] is not None),
        start=1,
    ):
        group["rank_by_permitted_abstraction"] = rank
    for group in groups:
        group.setdefault("rank_by_permitted_abstraction", None)

    all_abstractions = [
        row.permitted_abstraction_m3_year
        for row in matches if row.permitted_abstraction_m3_year is not None
    ]
    all_discharges = [
        row.permitted_discharge_m3_year
        for row in matches if row.permitted_discharge_m3_year is not None
    ]
    return {
        "operation": "summarize_permits",
        "scope": "Yerevan abstraction-location matches",
        "group_by": group_by,
        "active_on": active_date.isoformat() if active_date else None,
        "permit_row_count": len(matches),
        "distinct_permit_numbers": len({row.permit_number for row in matches}),
        "total_permitted_abstraction_m3_year": (
            round(sum(all_abstractions), 4) if all_abstractions else None
        ),
        "rows_without_permitted_abstraction": len(matches) - len(all_abstractions),
        "total_permitted_discharge_m3_year": (
            round(sum(all_discharges), 4) if all_discharges else None
        ),
        "rows_without_permitted_discharge": len(matches) - len(all_discharges),
        "groups": groups,
        "record_ids": [row.id for row in matches],
        "source_ids": sorted({row.source_id for row in matches}),
        "notes": [
            "Totals sum registered permit-row maxima; they are licensed quantities, not actual use.",
            "Groups carry an explicit rank_by_permitted_abstraction; rank 1 has the largest licensed abstraction total. Groups with no quantity are unranked.",
            "Repeated permit numbers can represent separate resources, purposes or locations, so row and distinct-number counts are both reported.",
            "Permit locations are text-only. A separate map layer contains only defensible named holder/facility candidates and does not locate wells or intakes.",
        ],
    }
