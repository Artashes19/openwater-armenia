"""Government water-resource management decision-support tools.

Provides deterministic regulatory analytics for the RA Water Committee, Ministry
of Environment, Yerevan Municipality, and Veolia Djur oversight:
1. build_water_ledger         : National (2024-2025) & Marz (2023) water-loss ledger,
                                Sevan legal compliance gap, recoverable-water target
                                scenario, and Yerevan 12-district + Kotayk ring load.
2. simulate_new_permit_impact : Pre-permit SNiP 2.04.02-84 water-load & cutoff-stress
                                checker for proposed multi-apartment construction permits.
3. build_entity_dossier       : Printable/exportable regulatory dossier for any entity
                                bundling verified facts, deep source links, latest
                                official metrics, upstream/downstream dependency chain,
                                and data-gap/limitation disclosures.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..datastore import DataStore
from .relations import trace_entity_relations
from .urban_water import (
    DISTRICT_CUTOFF_PROFILE,
    RISK_ORDER,
    analyze_water_losses_and_stress,
)

SNIP_L_PER_CAPITA_DAY = 200.0
SNIP_M3_PER_CAPITA_YEAR = SNIP_L_PER_CAPITA_DAY * 365.0 / 1000.0  # 73.0 m3/person/yr
PERSONS_PER_APARTMENT_NORM = 2.8
SNIP_PEAK_HOUR_FACTOR = 1.4  # Standard SNiP 2.04.02-84 daily/hourly peak demand factor
SECONDS_PER_YEAR = 365.0 * 86400.0
YEREVAN_2023_OFFICIAL_DRINKING_MCM = 59.8


def _primary_supply_sources_for_district(store: DataStore, district_id: str) -> list[dict[str, Any]]:
    """Extract official trunk drinking-water supply sources feeding a district from entity_relations."""
    sources = []
    for rel in store.relations_to.get(district_id, []):
        if rel.relation_type != "supplies_drinking_water":
            continue
        origin = store.feature(rel.from_entity_id)
        sources.append({
            "entity_id": rel.from_entity_id,
            "name": origin.name if origin else rel.from_entity_id,
            "notes": rel.notes,
            "source_id": rel.source_id,
        })
    return sources


def build_water_ledger(
    store: DataStore,
    *,
    year: int = 2023,
    target_loss_pct: float = 25.0,
) -> dict[str, Any]:
    """Build the executive national, regional (marz), and Yerevan district water-loss ledger."""
    target_loss_pct = max(5.0, min(60.0, float(target_loss_pct)))
    losses = analyze_water_losses_and_stress(store, year=year)

    # 1. National multi-year balance (Armstat 2024 & 2025 on admin:adm0:the-republic-of-armenia)
    armenia_id = "admin:adm0:the-republic-of-armenia"
    nat_df = store.observations_for([armenia_id])
    national_years: dict[int, dict[str, Any]] = {}
    if not nat_df.empty:
        for row in nat_df.itertuples(index=False):
            if row.metric not in {
                "water_abstraction_mcm",
                "water_consumption_mcm",
                "water_transit_loss_mcm",
                "water_transit_loss_pct",
            }:
                continue
            yr = int(str(row.timestamp)[:4])
            if row.value is None or row.value != row.value:
                continue
            national_years.setdefault(yr, {"year": yr})[row.metric] = round(float(row.value), 2)

    # 2. Lake Sevan official compliance snapshot (latest level vs Law on Lake Sevan required level)
    sevan_id = "lake:lake-sevan:36956"
    sevan_snapshot: dict[str, Any] = {"entity_id": sevan_id, "source_id": "src-swcadastre-sevan"}
    for metric_key, out_key in (
        ("lake_level_m", "latest_level_m"),
        ("lake_level_required_m", "required_level_m"),
        ("tunnel_inflow_mcm", "latest_tunnel_inflow_mcm"),
        ("release_mcm", "latest_release_mcm"),
    ):
        sdf = store.observations_for([sevan_id], metric_key)
        if not sdf.empty:
            valid = sdf.dropna(subset=["value"]).sort_values("timestamp")
            if not valid.empty:
                last = valid.iloc[-1]
                sevan_snapshot[out_key] = round(float(last["value"]), 3)
                sevan_snapshot[f"{out_key}_date"] = str(last["timestamp"])[:10]
    if "latest_level_m" in sevan_snapshot and "required_level_m" in sevan_snapshot:
        sevan_snapshot["legal_compliance_gap_m"] = round(
            sevan_snapshot["latest_level_m"] - sevan_snapshot["required_level_m"], 3
        )

    # 3. Marz waste & recoverable-water policy scenario (reducing losses above target_loss_pct)
    marz_ledger = []
    total_recoverable_mcm = 0.0
    for m in losses["marzes"]:
        abst = m.get("water_abstraction_mcm")
        loss_mcm = m.get("water_transit_loss_mcm")
        loss_pct = m.get("water_transit_loss_pct")
        recoverable = 0.0
        if abst and loss_mcm is not None and loss_pct is not None and loss_pct > target_loss_pct:
            target_loss_mcm = abst * (target_loss_pct / 100.0)
            recoverable = round(max(0.0, loss_mcm - target_loss_mcm), 2)
            total_recoverable_mcm += recoverable
        marz_ledger.append({
            **m,
            "recoverable_at_target_mcm": recoverable,
        })

    # 4. Yerevan districts enriched with primary Veolia drinking-water supply sources
    district_ledger = []
    for d in losses["yerevan_districts"]:
        district_ledger.append({
            **d,
            "primary_supply_sources": _primary_supply_sources_for_district(store, d["feature_id"]),
        })

    # 5. Greater Yerevan / Kotayk peri-urban ring summary
    ring_devs = [
        d for d in store.residential_developments.values()
        if d.district_id and not d.district_id.startswith("district:yerevan:")
    ]
    ring_summary = {
        "developments_count": len(ring_devs),
        "apartments_est": sum(d.apartments_est or 0 for d in ring_devs),
        "residents_est": sum(d.planned_residents_est or 0 for d in ring_devs),
        "demand_norm_mcm_year": round(sum(d.water_demand_norm_m3_year or 0.0 for d in ring_devs) / 1e6, 3),
        "notable_developments": [d.name_en for d in ring_devs[:8]],
    }

    total_devs = len(store.residential_developments)
    total_dev_mcm = round(
        sum(d.water_demand_norm_m3_year or 0.0 for d in store.residential_developments.values()) / 1e6,
        3,
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "year": year,
        "target_loss_pct": target_loss_pct,
        "national_balance_history": [national_years[y] for y in sorted(national_years)],
        "sevan_compliance": sevan_snapshot,
        "national_summary": {
            **losses["national_summary"],
            "total_recoverable_at_target_mcm": round(total_recoverable_mcm, 2),
            "target_loss_pct": target_loss_pct,
            "total_mapped_developments": total_devs,
            "total_mapped_residential_demand_mcm_year": total_dev_mcm,
            "share_of_yerevan_2023_drinking_pct": round(
                (total_dev_mcm / YEREVAN_2023_OFFICIAL_DRINKING_MCM) * 100.0, 2
            ),
        },
        "marz_ledger": marz_ledger,
        "yerevan_districts": district_ledger,
        "greater_yerevan_kotayk_ring": ring_summary,
        "source_ids": [
            "src-armstat-water",
            "src-swcadastre-sevan",
            "src-yerevan-residential-permits",
            "src-veolia-psrc-disclosures",
            "src-swcadastre-permits-yerevan",
            "src-yerevan-gis",
        ],
        "limitations": [
            f"Recoverable water ({round(total_recoverable_mcm, 2)} mln m3/yr) is a deterministic policy scenario assuming marzes above {target_loss_pct:.0f}% transit loss are rehabilitated down to {target_loss_pct:.0f}%, not a forecast.",
            "Residential apartment water demands are SNiP 2.04.02-84 engineering norm estimates (200 L/person/day) — NOT metered Veolia Djur consumption.",
            "National 2024-2025 Armstat figures are national totals; marz-level disaggregation uses the latest published 2023 Armstat regional tables.",
        ],
    }


def simulate_new_permit_impact(
    store: DataStore,
    *,
    district: str,
    apartments: int | None = None,
    planned_residents: int | None = None,
    commercial_factor: float = 1.0,
) -> dict[str, Any]:
    """Deterministic pre-permit water-load & cutoff-stress assessment for a proposed
    residential apartment development in a Yerevan district.
    """
    if apartments is None and planned_residents is None:
        return {"error": "Provide either 'apartments' or 'planned_residents' (> 0)."}
    if apartments is not None and apartments <= 0:
        return {"error": "'apartments' must be a positive integer."}
    if planned_residents is not None and planned_residents <= 0:
        return {"error": "'planned_residents' must be a positive integer."}
    commercial_factor = max(1.0, min(2.0, float(commercial_factor)))

    # Match district by ID, English name, or Armenian name
    q = district.strip().lower()
    matched_id: str | None = None
    for d_id, prof in DISTRICT_CUTOFF_PROFILE.items():
        feat = store.feature(d_id)
        hay = " ".join([
            d_id,
            prof["name_en"],
            feat.name if feat else "",
            feat.name_hy or "" if feat else "",
        ]).lower()
        if q == d_id.lower() or q == prof["name_en"].lower() or q in hay:
            matched_id = d_id
            break

    if matched_id is None:
        valid_names = ", ".join(sorted(p["name_en"] for p in DISTRICT_CUTOFF_PROFILE.values()))
        return {"error": f"Unknown Yerevan district '{district}'. Valid districts: {valid_names}."}

    prof = DISTRICT_CUTOFF_PROFILE[matched_id]
    dist_feat = store.feature(matched_id)
    est_residents = (
        int(planned_residents)
        if planned_residents is not None
        else round(int(apartments) * PERSONS_PER_APARTMENT_NORM)
    )
    est_apartments = (
        int(apartments)
        if apartments is not None
        else max(1, round(est_residents / PERSONS_PER_APARTMENT_NORM))
    )

    proposed_m3_year = round(est_residents * SNIP_M3_PER_CAPITA_YEAR * commercial_factor, 1)
    proposed_mcm_year = round(proposed_m3_year / 1e6, 4)
    proposed_l_s = round((proposed_m3_year * 1000.0) / SECONDS_PER_YEAR, 3)
    proposed_peak_l_s = round(proposed_l_s * SNIP_PEAK_HOUR_FACTOR, 3)

    # Existing 2020-2026 mapped developments in this district
    existing_devs = [
        d for d in store.residential_developments.values() if d.district_id == matched_id
    ]
    existing_m3_year = round(sum(d.water_demand_norm_m3_year or 0.0 for d in existing_devs), 1)
    post_permit_m3_year = round(existing_m3_year + proposed_m3_year, 1)
    post_permit_mcm_year = round(post_permit_m3_year / 1e6, 4)
    share_yerevan_drinking_pct = round(
        (proposed_mcm_year / YEREVAN_2023_OFFICIAL_DRINKING_MCM) * 100.0, 3
    )
    post_district_share_pct = round(
        (post_permit_mcm_year / YEREVAN_2023_OFFICIAL_DRINKING_MCM) * 100.0, 2
    )

    # Sewerage service gaps in this district from Yerevan Municipality GIS
    dist_geom = store.metric_geometry(matched_id)
    unsewered_count = 0
    if dist_geom is not None:
        for u in store.by_layer.get("utilities", []):
            if u.properties.get("subtype") == "unsewered_area":
                ug = store.metric_geometry(u.id)
                if ug is not None and dist_geom.intersects(ug):
                    unsewered_count += 1

    supply_sources = _primary_supply_sources_for_district(store, matched_id)
    base_risk = prof["cutoff_risk_level"]
    risk_score = RISK_ORDER.get(base_risk, 1)

    # Deterministic regulatory advisory tier
    if base_risk == "high" or proposed_mcm_year >= 0.25 or post_permit_mcm_year >= 1.0:
        advisory_level = "high_stress_upgrade_required"
        advisory_summary = (
            f"HIGH STRESS ({prof['name_en']}): Require binding Veolia Djur hydraulic capacity "
            "certificate & trunk-main upgrade commitment prior to construction permit approval."
        )
    elif base_risk == "elevated" or proposed_mcm_year >= 0.08 or unsewered_count > 0:
        advisory_level = "elevated_review_required"
        advisory_summary = (
            f"ELEVATED STRESS ({prof['name_en']}): Verify local booster pumping, daily regulating "
            "reservoir headroom, and sewerage tie-in capacity before final permit sign-off."
        )
    else:
        advisory_level = "moderate_monitoring"
        advisory_summary = (
            f"MODERATE ({prof['name_en']}): Standard Veolia Djur technical conditions and "
            "metered connection verification recommended."
        )

    return {
        "operation": "simulate_new_permit_impact",
        "district": {
            "feature_id": matched_id,
            "name_en": prof["name_en"],
            "name_hy": dist_feat.name if dist_feat else prof["name_en"],
            "cutoff_risk_level": base_risk,
            "risk_score": risk_score,
            "scheduled_2026_restriction": prof["scheduled_2026_restriction"],
            "cutoff_driver": prof["driver"],
            "primary_supply_sources": supply_sources,
            "sewerage_service_gap_polygons": unsewered_count,
        },
        "proposed_project": {
            "apartments": est_apartments,
            "planned_residents": est_residents,
            "commercial_factor": commercial_factor,
            "water_demand_norm_m3_year": proposed_m3_year,
            "water_demand_norm_mcm_year": proposed_mcm_year,
            "water_demand_norm_l_s": proposed_l_s,
            "peak_hour_demand_l_s": proposed_peak_l_s,
            "share_of_yerevan_2023_drinking_pct": share_yerevan_drinking_pct,
        },
        "district_cumulative": {
            "existing_2020_2026_developments": len(existing_devs),
            "existing_demand_norm_m3_year": existing_m3_year,
            "existing_demand_norm_mcm_year": round(existing_m3_year / 1e6, 4),
            "post_permit_demand_norm_m3_year": post_permit_m3_year,
            "post_permit_demand_norm_mcm_year": post_permit_mcm_year,
            "post_permit_share_of_yerevan_drinking_pct": post_district_share_pct,
        },
        "advisory": {
            "level": advisory_level,
            "summary": advisory_summary,
        },
        "source_ids": [
            "src-yerevan-residential-permits",
            "src-veolia-psrc-disclosures",
            "src-armstat-water",
            "src-yerevan-gis",
        ],
        "caveats": [
            "Pre-screening estimate based on SNiP 2.04.02-84 norm (200 L/capita/day, 2.8 persons/apt, peak factor 1.4) — NOT a hydraulic pipe-network simulation.",
            "Does not replace official Veolia Djur technical conditions (տեխնիկական պայմաններ) for pressure head and pipe diameter at the parcel tie-in point.",
        ],
    }


def build_entity_dossier(
    store: DataStore,
    entity_id: str,
    *,
    official_only: bool = False,
) -> dict[str, Any]:
    """Assemble a complete, printable regulatory dossier for any spatial entity."""
    feat = store.feature(entity_id)
    if feat is None:
        return {"error": f"Unknown entity '{entity_id}'."}

    src = store.source(feat.source_id)
    geom = store.geometry(feat.id)
    metric_geom = store.metric_geometry(feat.id)

    geometry_summary: dict[str, Any] = {
        "geometry_type": geom.geom_type if geom else None,
        "centroid": [round(geom.centroid.x, 5), round(geom.centroid.y, 5)] if geom else None,
        "bbox": [round(x, 5) for x in geom.bounds] if geom else None,
    }
    if metric_geom is not None:
        if metric_geom.geom_type in {"Polygon", "MultiPolygon"}:
            geometry_summary["area_km2"] = round(metric_geom.area / 1e6, 3)
        elif metric_geom.geom_type in {"LineString", "MultiLineString"}:
            geometry_summary["length_km"] = round(metric_geom.length / 1000.0, 3)

    # Latest observations snapshot per metric
    obs_df = store.observations_for([feat.id])
    if official_only and not obs_df.empty:
        obs_df = obs_df[obs_df["status"] == "official"]
    latest_metrics: list[dict[str, Any]] = []
    if not obs_df.empty:
        for metric_name, group in obs_df.groupby("metric"):
            valid = group.dropna(subset=["value"]).sort_values("timestamp")
            if valid.empty:
                continue
            last = valid.iloc[-1]
            latest_metrics.append({
                "metric": str(metric_name),
                "latest_value": round(float(last["value"]), 3),
                "unit": str(last["unit"] or ""),
                "latest_date": str(last["timestamp"])[:10],
                "record_count": int(len(valid)),
                "status": str(last["status"]),
                "source_id": str(last["source_id"]),
            })
        latest_metrics.sort(key=lambda item: item["metric"])

    relations = trace_entity_relations(
        store,
        entity_id=feat.id,
        direction="both",
        max_depth=2,
        official_only=official_only,
        limit=60,
    )

    used_source_ids = set(relations.get("source_ids") or [])
    used_source_ids.add(feat.source_id)
    for m in latest_metrics:
        used_source_ids.add(m["source_id"])

    citations = [
        store.source(sid).model_dump(mode="json")
        for sid in sorted(used_source_ids)
        if store.source(sid) is not None
    ]

    return {
        "dossier_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "official_only": official_only,
        "entity": {
            "id": feat.id,
            "name": feat.name,
            "name_hy": feat.name_hy,
            "layer": feat.layer,
            "kind": feat.kind,
            "status": feat.status,
            "trust_tier": feat.trust_tier,
            "source_id": feat.source_id,
            "source_url": feat.source_url or (src.url if src else None),
            "document_ref": feat.document_ref,
            "retrieved_at": feat.retrieved_at,
            "redistributable": src.redistributable if src else True,
            "license": src.license if src else None,
            "properties": feat.properties,
        },
        "geometry_summary": geometry_summary,
        "latest_observations": latest_metrics,
        "relations_summary": {
            "edge_count": relations.get("edge_count", 0),
            "connected_entity_count": relations.get("connected_entity_count", 0),
            "by_relation_type": relations.get("by_relation_type", {}),
            "connected_feature_ids": relations.get("connected_feature_ids", []),
            "edges": relations.get("edges", []),
        },
        "sources": citations,
        "caveats": [
            "Every metric preserves its original provenance status (official, secondary, or derived); zero simulated values exist in OpenWater Armenia.",
            "Residential apartment water demands are SNiP 2.04.02-84 engineering norm estimates, not metered consumption.",
            "Cadastre water-use permits report licensed maxima, not metered actual abstraction.",
        ],
    }
