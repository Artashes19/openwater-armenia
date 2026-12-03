"""Machine-readable operation traces and deterministic numeric-claim validation.

Tools remain the source of truth.  The model may select a compact claimable
fact returned by a tool, but the backend reconstructs the canonical claim from
the stored operation record and rejects any changed value, unit, date, entity
or source.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Literal, Sequence

from pydantic import BaseModel, Field

AnswerStatus = Literal["answered", "partial", "unavailable"]


class DataGap(BaseModel):
    requested_data: str
    reason: str


class ClaimFact(BaseModel):
    fact_id: str
    operation_id: str
    tool: str
    entity_id: str | None = None
    metric: str
    statistic: str
    value: float
    unit: str
    date: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    record_ids: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class NumericClaim(ClaimFact):
    statement: str


class OperationRecord(BaseModel):
    id: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    facts: list[ClaimFact] = Field(default_factory=list)
    elapsed_ms: float = 0.0


class GroundingSummary(BaseModel):
    submitted_claims: int = 0
    validated_claims: int = 0
    rejected_claims: int = 0
    unclaimed_numbers: list[str] = Field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.rejected_claims == 0 and not self.unclaimed_numbers


def build_operation_record(
    operation_id: str,
    tool: str,
    arguments: dict[str, Any],
    result: dict[str, Any],
    elapsed_ms: float,
) -> OperationRecord:
    return OperationRecord(
        id=operation_id,
        tool=tool,
        arguments=arguments,
        result=result,
        facts=extract_claimable_facts(operation_id, tool, result),
        elapsed_ms=round(float(elapsed_ms), 3),
    )


def model_tool_result(record: OperationRecord) -> dict[str, Any]:
    """Compact tool payload for the model; full support stays in the trace."""
    result = _without_record_ids(record.result)
    result["operation_id"] = record.id
    compact_facts = []
    for fact in record.facts:
        payload = fact.model_dump(mode="json", exclude={"record_ids", "tool"})
        for field in ("entity_id", "date", "period_start", "period_end"):
            payload[field] = payload.get(field) or ""
        compact_facts.append(payload)
    result["claimable_facts"] = compact_facts
    return result


def validate_claims(
    raw_claims: Any,
    operations: Sequence[OperationRecord],
    answer: str,
) -> tuple[list[NumericClaim], GroundingSummary, list[str]]:
    submitted = raw_claims if isinstance(raw_claims, list) else []
    facts = {fact.fact_id: fact for op in operations for fact in op.facts}
    claims: list[NumericClaim] = []
    warnings: list[str] = []

    for index, raw in enumerate(submitted, start=1):
        if not isinstance(raw, dict):
            warnings.append(f"Claim {index} was rejected because it was not an object.")
            continue
        fact_id = str(raw.get("fact_id") or "")
        fact = facts.get(fact_id)
        if fact is None:
            warnings.append(
                f"Claim {index} cited unknown fact id '{fact_id or '<missing>'}' and was rejected."
            )
            continue

        mismatches = _claim_mismatches(raw, fact)
        if mismatches:
            warnings.append(
                f"Claim {index} ({fact_id}) was rejected: " + "; ".join(mismatches) + "."
            )
            continue

        statement = str(raw["statement"]).strip()
        claims.append(NumericClaim(**fact.model_dump(), statement=statement))

    # Permit numbers are identifiers, not quantitative claims. They still have
    # to come from a tool result, so allow only the exact identifiers returned
    # by an operation in this run.
    supported_identifiers = {
        str(permit.get("permit_number"))
        for operation in operations
        for permit in (operation.result.get("permits") or [])
        if isinstance(permit, dict) and permit.get("permit_number") not in (None, "")
    }
    unclaimed = find_unclaimed_numbers(
        answer, claims, allowed_identifiers=supported_identifiers
    )
    if unclaimed:
        warnings.append(
            "Answer contains numeric text with no validated claim: " + ", ".join(unclaimed)
        )

    summary = GroundingSummary(
        submitted_claims=len(submitted),
        validated_claims=len(claims),
        rejected_claims=len(submitted) - len(claims),
        unclaimed_numbers=unclaimed,
    )
    return claims, summary, warnings


def _claim_mismatches(raw: dict[str, Any], fact: ClaimFact) -> list[str]:
    mismatches: list[str] = []
    exact_fields = {
        "operation_id": fact.operation_id,
        "entity_id": fact.entity_id or "",
        "metric": fact.metric,
        "statistic": fact.statistic,
        "unit": fact.unit,
        "date": fact.date or "",
        "period_start": fact.period_start or "",
        "period_end": fact.period_end or "",
    }
    for field, expected in exact_fields.items():
        actual = str(raw.get(field) or "")
        if actual != expected:
            mismatches.append(f"{field} is {actual!r}, expected {expected!r}")

    value = raw.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        mismatches.append("value is not numeric")
    elif not math.isclose(float(value), fact.value, rel_tol=1e-7, abs_tol=1e-7):
        mismatches.append(f"value is {value}, expected {fact.value}")

    actual_sources = raw.get("source_ids")
    if not isinstance(actual_sources, list) or set(map(str, actual_sources)) != set(fact.source_ids):
        mismatches.append(
            f"source_ids are {actual_sources!r}, expected {fact.source_ids!r}"
        )

    statement = str(raw.get("statement") or "").strip()
    if not statement:
        mismatches.append("statement is empty")
    else:
        unsupported = find_unclaimed_numbers(statement, [fact])
        if unsupported:
            mismatches.append(
                "statement contains numbers not supported by this fact: "
                + ", ".join(unsupported)
            )
    return mismatches


_NUMBER_RE = re.compile(
    r"(?<![\w])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?"
)

# Natural language normally states the magnitude of a negative directional
# result ("1.07 m below", "a 5% decline") even though the canonical tool fact
# remains signed.  This equivalence is deliberately limited to statistics whose
# sign has directional meaning; arbitrary negative measurements do not get it.
_DIRECTIONAL_STATISTICS = {
    "change",
    "change_pct",
    "difference",
    "difference_a_minus_b",
    "slope_per_day",
}


def find_unclaimed_numbers(
    answer: str,
    claims: Sequence[ClaimFact],
    *,
    allowed_identifiers: Iterable[str] = (),
) -> list[str]:
    allowed_values: list[float] = []
    for claim in claims:
        allowed_values.append(claim.value)
        if claim.value < 0 and claim.statistic in _DIRECTIONAL_STATISTICS:
            allowed_values.append(abs(claim.value))
    identifiers = {str(value) for value in allowed_identifiers}
    allowed_date_parts: set[int] = set()
    for claim in claims:
        for date_value in (claim.date, claim.period_start, claim.period_end):
            if not date_value:
                continue
            allowed_date_parts.update(int(part) for part in date_value.split("-") if part.isdigit())

    unsupported: list[str] = []
    for token in _NUMBER_RE.findall(answer):
        if token in identifiers:
            continue
        cleaned = token.replace(",", "").rstrip("%")
        try:
            value = float(cleaned)
        except ValueError:
            continue
        if int(value) in allowed_date_parts and value.is_integer():
            continue
        decimals = len(cleaned.split(".", 1)[1]) if "." in cleaned else 0
        if any(math.isclose(value, round(v, decimals), abs_tol=10 ** (-decimals) / 2)
               for v in allowed_values):
            continue
        if token not in unsupported:
            unsupported.append(token)
    return unsupported


def extract_claimable_facts(
    operation_id: str,
    tool: str,
    result: dict[str, Any],
) -> list[ClaimFact]:
    facts: list[ClaimFact] = []
    root_sources = _strings(result.get("source_ids"))

    def add(
        metric: str,
        statistic: str,
        value: Any,
        unit: str = "",
        *,
        entity_id: str | None = None,
        date: str | None = None,
        period_start: str | None = None,
        period_end: str | None = None,
        record_ids: Iterable[Any] = (),
        source_ids: Iterable[Any] = (),
    ) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return
        number = float(value)
        if not math.isfinite(number):
            return
        facts.append(ClaimFact(
            fact_id=f"{operation_id}:fact-{len(facts) + 1}",
            operation_id=operation_id,
            tool=tool,
            entity_id=entity_id,
            metric=metric,
            statistic=statistic,
            value=number,
            unit=unit,
            date=date,
            period_start=period_start,
            period_end=period_end,
            record_ids=_strings(record_ids),
            source_ids=_strings(source_ids) or root_sources,
        ))

    if tool == "aggregate_timeseries":
        metric, unit = str(result.get("metric") or ""), str(result.get("unit") or "")
        for row in result.get("results") or []:
            if not isinstance(row, dict) or not row.get("available"):
                continue
            entity = str(row.get("feature_id") or "") or None
            records, sources = row.get("record_ids") or [], row.get("source_ids") or root_sources
            for point in row.get("points") or []:
                if isinstance(point, dict):
                    add(metric, "value", point.get("value"), point.get("unit") or unit,
                        entity_id=entity, date=point.get("timestamp"),
                        record_ids=[point.get("record_id")],
                        source_ids=[point.get("source_id")])
            for statistic in ("mean", "min", "max"):
                add(metric, statistic, row.get(statistic), unit, entity_id=entity,
                    period_start=row.get("first_observation"),
                    period_end=row.get("last_observation"), record_ids=records,
                    source_ids=sources)
            add(metric, "n_values", row.get("n_values"), "count", entity_id=entity,
                period_start=row.get("first_observation"),
                period_end=row.get("last_observation"), record_ids=records,
                source_ids=sources)
            add(metric, "rank", row.get("rank"), "rank", entity_id=entity,
                period_start=row.get("first_observation"),
                period_end=row.get("last_observation"), record_ids=records,
                source_ids=sources)
            trend = row.get("trend") or {}
            add(metric, "slope_per_day", trend.get("slope_per_day"), f"{unit}/day",
                entity_id=entity, period_start=row.get("first_observation"),
                period_end=row.get("last_observation"), record_ids=records,
                source_ids=sources)

    elif tool == "compare_metrics":
        left, right = result.get("left") or {}, result.get("right") or {}
        for side_name, side in (("left_value", left), ("right_value", right)):
            if side.get("available"):
                add(str(side.get("metric") or ""), side_name, side.get("value"),
                    str(side.get("unit") or ""), entity_id=side.get("feature_id"),
                    date=side.get("matched_date"), record_ids=[side.get("record_id")],
                    source_ids=[side.get("source_id")])
        if result.get("comparable") and result.get("dates_aligned"):
            left_metric, right_metric = left.get("metric"), right.get("metric")
            metric = (str(left_metric) if left_metric == right_metric
                      else f"{left_metric}_minus_{right_metric}")
            entity = left.get("feature_id") if left.get("feature_id") == right.get("feature_id") else None
            records = [left.get("record_id"), right.get("record_id")]
            sources = [left.get("source_id"), right.get("source_id")]
            date = left.get("matched_date") if left.get("matched_date") == right.get("matched_date") else None
            add(metric, "difference", result.get("difference"), result.get("unit") or "",
                entity_id=entity, date=date, record_ids=records, source_ids=sources)
            add(metric, "absolute_difference", result.get("absolute_difference"),
                result.get("unit") or "", entity_id=entity, date=date,
                record_ids=records, source_ids=sources)
            add(metric, "percent_difference", result.get("percent_difference"), "%",
                entity_id=entity, date=date, record_ids=records, source_ids=sources)

    elif tool == "compare_periods":
        metric, unit = str(result.get("metric") or ""), str(result.get("unit") or "")
        recent_period, previous_period = result.get("recent_period") or {}, result.get("previous_period") or {}
        add("period_length_days", "period_days", result.get("period_days"), "days")
        for row in result.get("results") or []:
            if not isinstance(row, dict):
                continue
            entity = row.get("feature_id")
            recent, previous = row.get("recent") or {}, row.get("previous") or {}
            add(metric, "recent_mean", recent.get("mean"), unit, entity_id=entity,
                period_start=recent_period.get("start"), period_end=recent_period.get("end"),
                record_ids=recent.get("record_ids") or [], source_ids=recent.get("source_ids") or [])
            add(metric, "previous_mean", previous.get("mean"), unit, entity_id=entity,
                period_start=previous_period.get("start"), period_end=previous_period.get("end"),
                record_ids=previous.get("record_ids") or [], source_ids=previous.get("source_ids") or [])
            records = (recent.get("record_ids") or []) + (previous.get("record_ids") or [])
            sources = (recent.get("source_ids") or []) + (previous.get("source_ids") or [])
            add(metric, "change", row.get("change"), unit, entity_id=entity,
                period_start=previous_period.get("start"), period_end=recent_period.get("end"),
                record_ids=records, source_ids=sources)
            add(metric, "change_pct", row.get("change_pct"), "%", entity_id=entity,
                period_start=previous_period.get("start"), period_end=recent_period.get("end"),
                record_ids=records, source_ids=sources)

    elif tool == "compare_regions":
        metric, unit = str(result.get("metric") or ""), str(result.get("unit") or "")
        window = result.get("window") or {}
        for index, region in enumerate(result.get("regions") or [], start=1):
            if isinstance(region, dict):
                add(metric, f"region_{index}_mean", region.get("mean_of_feature_means"), unit,
                    entity_id=str(region.get("label") or f"region_{index}"),
                    period_start=window.get("start"), period_end=window.get("end"))
        add(metric, "difference_a_minus_b", result.get("difference_a_minus_b"), unit,
            period_start=window.get("start"), period_end=window.get("end"))

    elif tool == "features_in_region":
        add("feature_count", "count", result.get("count"), "count")
        for layer, count in (result.get("count_by_layer") or {}).items():
            add(f"{layer}_count", "count", count, "count")
        for feature in result.get("features") or []:
            if not isinstance(feature, dict):
                continue
            sources = [feature.get("source_id")]
            for key, unit in (("length_km_in_region", "km"), ("area_km2_in_region", "km2")):
                add(key, key, feature.get(key), unit, entity_id=feature.get("id"), source_ids=sources)

    elif tool == "count_features_by_category":
        root_records = result.get("record_ids") or []
        add("feature_count", "total", result.get("total"), "count",
            record_ids=root_records)
        for layer, count in (result.get("count_by_layer") or {}).items():
            groups = [
                group for group in result.get("groups") or []
                if isinstance(group, dict) and group.get("layer") == layer
            ]
            add("feature_count", "layer_count", count, "count",
                entity_id=str(layer),
                record_ids=[item for group in groups for item in group.get("record_ids") or []],
                source_ids=[item for group in groups for item in group.get("source_ids") or []])
        grouped_by = str(result.get("grouped_by") or "category")
        for group in result.get("groups") or []:
            if not isinstance(group, dict):
                continue
            layer = str(group.get("layer") or "layer")
            category = str(group.get(grouped_by) or f"(no {grouped_by})")
            entity = f"{layer}:{category}"
            records = group.get("record_ids") or []
            sources = group.get("source_ids") or []
            add("feature_count", "group_count", group.get("count"), "count",
                entity_id=entity, record_ids=records, source_ids=sources)
            add("feature_length", "group_length_km", group.get("length_km"), "km",
                entity_id=entity, record_ids=records, source_ids=sources)
            add("feature_area", "group_area_km2", group.get("area_km2"), "km2",
                entity_id=entity, record_ids=records, source_ids=sources)

    elif tool == "nearby_features":
        add("match_count", "count", result.get("count"), "count")
        add("reference_count", "count", result.get("reference_count"), "count")
        add("search_radius", "radius_m", result.get("radius_m"), "m")
        add("search_radius", "radius_km", result.get("radius_km"), "km")
        for match in result.get("matches") or []:
            if not isinstance(match, dict):
                continue
            sources = [match.get("source_id"), match.get("nearest_feature_source_id")]
            add("distance", "distance_m", match.get("distance_m"), "m",
                entity_id=match.get("id"), source_ids=sources)
            add("distance", "distance_km", match.get("distance_km"), "km",
                entity_id=match.get("id"), source_ids=sources)

    elif tool == "trace_network":
        entity = result.get("start_feature_id")
        for metric, statistic, key, unit in (
            ("reach_count", "count", "count", "count"),
            ("network_length", "total_length_km", "total_length_km", "km"),
            ("catchment_area", "start_catchment_km2", "start_catchment_km2", "km2"),
            ("discharge_avg", "start_discharge_avg_m3s", "start_discharge_avg_m3s", "m3/s"),
            ("network_resolution", "network_resolution_m", "network_resolution_m", "m"),
        ):
            add(metric, statistic, result.get(key), unit, entity_id=entity)

    elif tool == "feature_details":
        add("feature_count", "count", result.get("count"), "count")
        for feature in result.get("features") or []:
            if not isinstance(feature, dict):
                continue
            entity, sources = feature.get("id"), [feature.get("source_id")]
            add("observation_count", "count", feature.get("observation_count"), "count",
                entity_id=entity, source_ids=sources)
            add("length", "length_km", feature.get("length_km"), "km",
                entity_id=entity, source_ids=sources)
            add("area", "area_km2", feature.get("area_km2"), "km2",
                entity_id=entity, source_ids=sources)

    elif tool == "search_permits":
        active_on = result.get("active_on")
        add("permit_row_count", "matching_rows", result.get("count"), "count",
            date=active_on)
        add("permit_row_count", "returned_rows", result.get("returned_count"), "count",
            date=active_on)
        for permit in result.get("permits") or []:
            if not isinstance(permit, dict):
                continue
            entity = str(permit.get("id") or "") or None
            records = [permit.get("id")]
            sources = [permit.get("source_id")]
            dates = {
                "period_start": permit.get("valid_from"),
                "period_end": permit.get("valid_to"),
            }
            for metric, unit in (
                ("permitted_abstraction_m3_year", "m3/year"),
                ("permitted_abstraction_l_s", "l/s"),
                ("permitted_discharge_m3_year", "m3/year"),
                ("permitted_discharge_l_s", "l/s"),
            ):
                add(metric, "licensed_maximum", permit.get(metric), unit,
                    entity_id=entity, record_ids=records, source_ids=sources, **dates)

    elif tool == "summarize_permits":
        root_records = result.get("record_ids") or []
        active_on = result.get("active_on")
        for metric, statistic, key, unit in (
            ("permit_row_count", "count", "permit_row_count", "count"),
            ("permit_number_count", "distinct", "distinct_permit_numbers", "count"),
            ("permitted_abstraction_m3_year", "licensed_total", "total_permitted_abstraction_m3_year", "m3/year"),
            ("permitted_abstraction_m3_year", "missing_rows", "rows_without_permitted_abstraction", "count"),
            ("permitted_discharge_m3_year", "licensed_total", "total_permitted_discharge_m3_year", "m3/year"),
            ("permitted_discharge_m3_year", "missing_rows", "rows_without_permitted_discharge", "count"),
        ):
            add(metric, statistic, result.get(key), unit, date=active_on,
                record_ids=root_records)
        for group in result.get("groups") or []:
            if not isinstance(group, dict):
                continue
            entity = str(group.get("group") or "") or None
            records = group.get("record_ids") or []
            for metric, statistic, key, unit in (
                ("permitted_abstraction_m3_year", "group_rank", "rank_by_permitted_abstraction", "rank"),
                ("permit_row_count", "group_count", "permit_row_count", "count"),
                ("permit_number_count", "group_distinct", "distinct_permit_numbers", "count"),
                ("permitted_abstraction_m3_year", "group_licensed_total", "total_permitted_abstraction_m3_year", "m3/year"),
                ("permitted_abstraction_m3_year", "group_missing_rows", "rows_without_permitted_abstraction", "count"),
                ("permitted_discharge_m3_year", "group_licensed_total", "total_permitted_discharge_m3_year", "m3/year"),
                ("permitted_discharge_m3_year", "group_missing_rows", "rows_without_permitted_discharge", "count"),
            ):
                add(metric, statistic, group.get(key), unit, entity_id=entity,
                    date=active_on, record_ids=records)

    elif tool == "trace_entity_relations":
        entity = (result.get("entity") or {}).get("id")
        add("relation_edge_count", "count", result.get("edge_count"), "count", entity_id=entity)
        add("connected_entity_count", "count", result.get("connected_entity_count"), "count", entity_id=entity)
        for edge in result.get("edges") or []:
            if isinstance(edge, dict) and edge.get("quantity") is not None:
                add(
                    str(edge.get("relation_type") or "relation"),
                    "edge_quantity",
                    edge.get("quantity"),
                    str(edge.get("unit") or ""),
                    entity_id=edge.get("from_entity_id"),
                    source_ids=[edge.get("source_id")],
                )

    elif tool == "analyze_residential_water_pressure":
        summary = result.get("summary") or {}
        for metric, stat, key, unit in (
            ("residential_development_count", "count", "development_count", "count"),
            ("residential_apartments_est", "total", "total_apartments_est", "apartments"),
            ("residential_residents_est", "total", "total_planned_residents_est", "residents"),
            ("water_demand_norm_m3_year", "norm_total", "total_water_demand_norm_m3_year", "m3/year"),
            ("water_demand_norm_mcm_year", "norm_total", "total_water_demand_norm_mcm_year", "mln m3/year"),
            ("water_demand_norm_l_s", "norm_total", "total_water_demand_norm_l_s", "l/s"),
            ("water_use_drinking_mcm", "official_baseline", "yerevan_2023_official_drinking_mcm", "mln m3"),
            ("share_of_yerevan_drinking_pct", "norm_share", "share_of_yerevan_2023_drinking_pct", "%"),
            ("high_cutoff_risk_developments", "count", "high_cutoff_risk_developments", "count"),
        ):
            add(metric, stat, summary.get(key), unit)
        for dist in result.get("by_district") or []:
            if not isinstance(dist, dict):
                continue
            did = dist.get("district_id")
            for metric, key, unit in (
                ("residential_development_count", "development_count", "count"),
                ("residential_apartments_est", "total_apartments_est", "apartments"),
                ("residential_residents_est", "total_planned_residents_est", "residents"),
                ("water_demand_norm_m3_year", "total_water_demand_norm_m3_year", "m3/year"),
                ("water_demand_norm_mcm_year", "total_water_demand_norm_mcm_year", "mln m3/year"),
                ("water_demand_norm_l_s", "total_water_demand_norm_l_s", "l/s"),
                ("share_of_yerevan_drinking_pct", "share_of_yerevan_2023_drinking_pct", "%"),
            ):
                add(metric, "district_total", dist.get(key), unit, entity_id=did)
        for dev in result.get("developments") or []:
            if not isinstance(dev, dict):
                continue
            eid = dev.get("entity_id")
            srcs = [dev.get("source_id")]
            for metric, stat, key, unit in (
                ("permit_year", "year", "permit_year", "year"),
                ("buildings_count", "count", "buildings_count", "buildings"),
                ("apartments_est", "estimate", "apartments_est", "apartments"),
                ("planned_residents_est", "estimate", "planned_residents_est", "residents"),
                ("area_ha", "area", "area_ha", "ha"),
                ("water_demand_norm_m3_year", "norm_estimate", "water_demand_norm_m3_year", "m3/year"),
                ("water_demand_norm_l_s", "norm_estimate", "water_demand_norm_l_s", "l/s"),
            ):
                add(metric, stat, dev.get(key), unit, entity_id=eid, source_ids=srcs)

    elif tool == "analyze_water_losses_and_stress":
        year_date = f"{result.get('year', 2023)}-12-31"
        ns = result.get("national_summary") or {}
        for metric, key, unit in (
            ("water_abstraction_mcm", "total_marz_abstraction_mcm", "mln m3"),
            ("water_transit_loss_mcm", "total_marz_transit_loss_mcm", "mln m3"),
            ("water_transit_loss_pct", "marz_reported_transit_loss_pct", "%"),
            ("veolia_nrw_pct", "veolia_system_nrw_context_pct", "%"),
        ):
            add(metric, "national_summary", ns.get(key), unit, date=year_date)
        for m in result.get("marzes") or []:
            if not isinstance(m, dict):
                continue
            fid = m.get("feature_id")
            for metric, unit in (
                ("water_abstraction_mcm", "mln m3"),
                ("water_consumption_mcm", "mln m3"),
                ("water_transit_loss_mcm", "mln m3"),
                ("water_transit_loss_pct", "%"),
                ("water_use_drinking_mcm", "mln m3"),
                ("water_use_agriculture_mcm", "mln m3"),
                ("wastewater_discharge_mcm", "mln m3"),
            ):
                add(metric, "official_marz_value", m.get(metric), unit,
                    entity_id=fid, date=year_date, source_ids=["src-armstat-water"])
        for d in result.get("yerevan_districts") or []:
            if not isinstance(d, dict):
                continue
            did = d.get("feature_id")
            for metric, key, unit in (
                ("residential_development_count", "residential_developments_count", "count"),
                ("residential_demand_norm_m3_year", "residential_demand_norm_m3_year", "m3/year"),
                ("residential_demand_norm_mcm_year", "residential_demand_norm_mcm_year", "mln m3/year"),
                ("cadastre_permit_rows", "cadastre_permit_rows", "count"),
                ("cadastre_permitted_abstraction_m3_year", "cadastre_permitted_abstraction_m3_year", "m3/year"),
                ("sewerage_service_gap_polygons", "sewerage_service_gap_polygons", "count"),
            ):
                add(metric, "district_profile", d.get(key), unit, entity_id=did)

    elif tool == "simulate_new_permit_impact":
        did = (result.get("district") or {}).get("feature_id")
        prop = result.get("proposed_project") or {}
        for metric, key, unit in (
            ("proposed_apartments", "apartments", "apartments"),
            ("proposed_residents", "planned_residents", "residents"),
            ("water_demand_norm_m3_year", "water_demand_norm_m3_year", "m3/year"),
            ("water_demand_norm_mcm_year", "water_demand_norm_mcm_year", "mln m3/year"),
            ("water_demand_norm_l_s", "water_demand_norm_l_s", "l/s"),
            ("peak_hour_demand_l_s", "peak_hour_demand_l_s", "l/s"),
            ("share_of_yerevan_drinking_pct", "share_of_yerevan_2023_drinking_pct", "%"),
        ):
            add(metric, "proposed_permit_norm", prop.get(key), unit, entity_id=did)
        cum = result.get("district_cumulative") or {}
        for metric, key, unit in (
            ("existing_developments", "existing_2020_2026_developments", "count"),
            ("existing_demand_norm_mcm_year", "existing_demand_norm_mcm_year", "mln m3/year"),
            ("post_permit_demand_norm_mcm_year", "post_permit_demand_norm_mcm_year", "mln m3/year"),
            ("post_permit_share_of_yerevan_drinking_pct", "post_permit_share_of_yerevan_drinking_pct", "%"),
        ):
            add(metric, "post_permit_cumulative", cum.get(key), unit, entity_id=did)

    elif tool == "list_available_data":
        add("observation_count", "count", result.get("observation_count"), "count")
        add("features_with_observations", "count", result.get("features_with_observations"), "count")
        add("permit_row_count", "count", (result.get("permits") or {}).get("row_count"), "count")
        for layer, item in (result.get("layers") or {}).items():
            if isinstance(item, dict):
                add(f"{layer}_count", "count", item.get("feature_count"), "count")
        for metric in result.get("metrics") or []:
            if isinstance(metric, dict):
                add(str(metric.get("key") or "metric"), "observation_count",
                    metric.get("observation_count"), "count")
                add(str(metric.get("key") or "metric"), "features_with_data",
                    metric.get("features_with_data"), "count")

    return facts


def _without_record_ids(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_record_ids(item)
            for key, item in value.items()
            if key not in {"record_id", "record_ids"}
        }
    if isinstance(value, list):
        return [_without_record_ids(item) for item in value]
    return value


def _strings(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, int, float)):
        values = [values]
    return sorted({str(value) for value in values if value not in (None, "")})
