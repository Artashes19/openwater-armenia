"""Deterministic analysis of recent residential apartment permits (2020-2026),
official Armstat transit losses (>50% water waste tracking), and Yerevan water-cutoff
risk zones.

Every metric preserves strict provenance:
- Armstat abstraction, consumption, and transit losses are official regional statistics.
- State Water Cadastre permit totals are official licensed maxima.
- Residential apartment water demand is explicitly labelled as a SNiP 2.04.02-84 /
  Armstat norm-based engineering estimate — never metered usage.
- Cutoff-risk levels reflect Veolia Djur / Water Committee public disclosures and
  Yerevan Municipality GIS infrastructure service gaps.
"""
from __future__ import annotations

from typing import Any

from ..datastore import DataStore

# Published Veolia Djur / Water Committee 2025-2026 supply-stress context per district
# (based on Feb 2026 17-hour May-Sep schedule framework & capital rehabilitation priorities).
DISTRICT_CUTOFF_PROFILE: dict[str, dict[str, Any]] = {
    "district:yerevan:01-001": {
        "name_en": "Ajapnyak",
        "cutoff_risk_level": "high",
        "scheduled_2026_restriction": "17h/day (07:00-24:00) proposed May-Sep 2026; averted via emergency capital works",
        "driver": "Explosive residential growth (incl. Defanse Housing >45,000 planned residents) + aging northwestern mains",
    },
    "district:yerevan:01-007": {
        "name_en": "Malatia-Sebastia",
        "cutoff_risk_level": "high",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026; major Veolia pipeline overhaul priority",
        "driver": "Dense Monte Melkonyan / Tsitsernakaberd high-rise corridor + legacy pipeline replacement tie-ins",
    },
    "district:yerevan:01-008": {
        "name_en": "Nor Nork",
        "cutoff_risk_level": "high",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026; frequent elevation pressure drops",
        "driver": "High-elevation eastern slope pumping dependency + Davit-Bek / Moldovakan apartment expansion",
    },
    "district:yerevan:01-010": {
        "name_en": "Nubarashen",
        "cutoff_risk_level": "high",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026; outer-ring capital priority zone",
        "driver": "Peripheral elevated distribution tail-end with higher outage vulnerability",
    },
    "district:yerevan:01-004": {
        "name_en": "Davtashen",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026 (seasonal plateau pressure management)",
        "driver": "Elevated northern plateau + intensive Anastas Mikoyan / Tigran Petrosyan multi-block construction",
    },
    "district:yerevan:01-006": {
        "name_en": "Kentron",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026 for selected central addresses",
        "driver": "High-rise central infill (Byuregh, Firdus) loading legacy Soviet-era distribution pipes",
    },
    "district:yerevan:01-002": {
        "name_en": "Avan",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026 for peripheral sectors",
        "driver": "Northeastern slope expansion (Leveloft, Avan Towers) on peripheral conduits",
    },
    "district:yerevan:01-012": {
        "name_en": "Kanaker-Zeytun",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026; fed by Arzakan-Kanaker-Zovuni trunk main",
        "driver": "High-elevation plateau sensitive to Arzakan-Kanaker-Zovuni trunk accidents",
    },
    "district:yerevan:01-011": {
        "name_en": "Shengavit",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026; high industrial groundwater permit density",
        "driver": "Industrial-to-residential conversion along Arshakunyats Ave + highest Cadastre groundwater permit concentration",
    },
    "district:yerevan:01-005": {
        "name_en": "Erebuni",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026 for southeastern sectors",
        "driver": "Southeastern residential growth + unsewered peripheral pockets",
    },
    "district:yerevan:01-009": {
        "name_en": "Nork-Marash",
        "cutoff_risk_level": "elevated",
        "scheduled_2026_restriction": "Frequent short-term planned cutoffs during 2024-2026 network modernization",
        "driver": "Steep hillside pressure zones undergoing active Veolia pipeline replacement",
    },
    "district:yerevan:01-003": {
        "name_en": "Arabkir",
        "cutoff_risk_level": "moderate",
        "scheduled_2026_restriction": "17h/day proposed May-Sep 2026 for selected addresses; modernized corridors",
        "driver": "Dense urban infill along Komitas Ave; active Veolia modernization",
    },
}

RISK_ORDER = {"high": 3, "elevated": 2, "moderate": 1, "low": 0}


def analyze_residential_water_pressure(
    store: DataStore,
    *,
    district_query: str | None = None,
    min_year: int = 2020,
    max_year: int = 2026,
    cutoff_risk: str | None = None,
) -> dict[str, Any]:
    """Analyze 2020-2026 Yerevan residential apartment developments, norm-based
    water demand estimates, and district cutoff-risk hotspots.
    """
    devs = list(store.residential_developments.values())
    filtered = []
    for d in devs:
        if d.permit_year < min_year or d.permit_year > max_year:
            continue
        if district_query:
            q = district_query.strip().lower()
            dist_feat = store.feature(d.district_id) if d.district_id else None
            hay = " ".join([
                d.district_name,
                dist_feat.name if dist_feat else "",
                dist_feat.name_hy or "" if dist_feat else "",
                d.address,
                d.name_en,
                d.name_hy or "",
            ]).lower()
            if q not in hay:
                continue
        if cutoff_risk and d.cutoff_risk_level != cutoff_risk.lower():
            continue
        filtered.append(d)

    # Official Yerevan 2023 drinking water use from Armstat (for scale comparison)
    yerevan_drink_df = store.observations_for(["admin:adm1:yerevan"], "water_use_drinking_mcm")
    yerevan_drink_mcm = (
        float(yerevan_drink_df.dropna(subset=["value"]).sort_values("timestamp").iloc[-1]["value"])
        if not yerevan_drink_df.empty and not yerevan_drink_df["value"].isna().all()
        else None
    )

    # Aggregate by district
    by_district: dict[str, dict[str, Any]] = {}
    for d in filtered:
        key = d.district_id or d.district_name
        bucket = by_district.setdefault(
            key,
            {
                "district_id": d.district_id,
                "district_name": d.district_name,
                "district_name_hy": store.feature(d.district_id).name_hy if (d.district_id and store.feature(d.district_id)) else None,
                "development_count": 0,
                "total_buildings": 0,
                "total_apartments_est": 0,
                "total_planned_residents_est": 0,
                "total_water_demand_norm_m3_year": 0.0,
                "total_water_demand_norm_mcm_year": 0.0,
                "total_water_demand_norm_l_s": 0.0,
                "cutoff_risk_level": DISTRICT_CUTOFF_PROFILE.get(d.district_id or "", {}).get("cutoff_risk_level", d.cutoff_risk_level),
                "cutoff_driver": DISTRICT_CUTOFF_PROFILE.get(d.district_id or "", {}).get("driver", d.cutoff_notes),
                "developments": [],
                "feature_ids": [],
            },
        )
        bucket["development_count"] += 1
        bucket["total_buildings"] += int(d.buildings_count or 0)
        bucket["total_apartments_est"] += int(d.apartments_est or 0)
        bucket["total_planned_residents_est"] += int(d.planned_residents_est or 0)
        bucket["total_water_demand_norm_m3_year"] += float(d.water_demand_norm_m3_year or 0.0)
        bucket["total_water_demand_norm_l_s"] += float(d.water_demand_norm_l_s or 0.0)
        bucket["developments"].append(d.name_en)
        bucket["feature_ids"].append(d.entity_id)

    districts_ranked = []
    for b in by_district.values():
        b["total_water_demand_norm_m3_year"] = round(b["total_water_demand_norm_m3_year"], 1)
        b["total_water_demand_norm_mcm_year"] = round(b["total_water_demand_norm_m3_year"] / 1e6, 3)
        b["total_water_demand_norm_l_s"] = round(b["total_water_demand_norm_l_s"], 2)
        if yerevan_drink_mcm and yerevan_drink_mcm > 0:
            b["share_of_yerevan_2023_drinking_pct"] = round(
                (b["total_water_demand_norm_mcm_year"] / yerevan_drink_mcm) * 100.0, 2
            )
        districts_ranked.append(b)

    districts_ranked.sort(
        key=lambda x: (-x["total_water_demand_norm_m3_year"], -RISK_ORDER.get(x["cutoff_risk_level"], 0))
    )

    total_m3 = round(sum(float(d.water_demand_norm_m3_year or 0.0) for d in filtered), 1)
    total_mcm = round(total_m3 / 1e6, 3)
    total_ls = round(sum(float(d.water_demand_norm_l_s or 0.0) for d in filtered), 2)
    total_apts = sum(int(d.apartments_est or 0) for d in filtered)
    total_residents = sum(int(d.planned_residents_est or 0) for d in filtered)

    items = [
        {
            "id": d.id,
            "entity_id": d.entity_id,
            "name_en": d.name_en,
            "name_hy": d.name_hy,
            "developer": d.developer,
            "district_id": d.district_id,
            "district_name": d.district_name,
            "address": d.address,
            "permit_year": d.permit_year,
            "buildings_count": d.buildings_count,
            "apartments_est": d.apartments_est,
            "planned_residents_est": d.planned_residents_est,
            "area_ha": d.area_ha,
            "water_demand_norm_m3_year": d.water_demand_norm_m3_year,
            "water_demand_norm_l_s": d.water_demand_norm_l_s,
            "cutoff_risk_level": d.cutoff_risk_level,
            "cutoff_notes": d.cutoff_notes,
            "source_id": d.source_id,
            "source_url": d.source_url,
        }
        for d in sorted(filtered, key=lambda x: -(x.water_demand_norm_m3_year or 0.0))
    ]

    source_ids = sorted({d.source_id for d in filtered} | {"src-veolia-psrc-disclosures", "src-armstat-water"})

    return {
        "operation": "analyze_residential_water_pressure",
        "filters": {
            "district_query": district_query,
            "min_year": min_year,
            "max_year": max_year,
            "cutoff_risk": cutoff_risk,
        },
        "summary": {
            "development_count": len(filtered),
            "total_apartments_est": total_apts,
            "total_planned_residents_est": total_residents,
            "total_water_demand_norm_m3_year": total_m3,
            "total_water_demand_norm_mcm_year": total_mcm,
            "total_water_demand_norm_l_s": total_ls,
            "yerevan_2023_official_drinking_mcm": yerevan_drink_mcm,
            "share_of_yerevan_2023_drinking_pct": (
                round((total_mcm / yerevan_drink_mcm) * 100.0, 2)
                if yerevan_drink_mcm else None
            ),
            "high_cutoff_risk_developments": sum(1 for d in filtered if d.cutoff_risk_level == "high"),
        },
        "by_district": districts_ranked,
        "developments": items,
        "feature_ids": [d.entity_id for d in filtered],
        "source_ids": source_ids,
        "caveats": [
            "Water demand figures are norm-based engineering estimates (SNiP 2.04.02-84: 200 L/capita/day = 73.0 m3/person/yr), NOT metered consumption.",
            "Represents a curated set of major 2020-2026 residential apartment developments (e.g. Defanse Housing), not all ~4,000+ annual municipal building permits.",
            "Veolia Djur's Feb 2026 17-hour May-Sep restriction schedule was officially averted in July 2026 via emergency capital works, but highlights the districts under highest seasonal supply pressure.",
        ],
    }


def analyze_water_losses_and_stress(store: DataStore, year: int = 2023) -> dict[str, Any]:
    """Build the evidence-backed national marz water-loss & usage dataset AND
    Yerevan district cutoff-risk & residential pressure overlay.

    100% grounded in official Armstat statistics, State Water Cadastre permits,
    Yerevan Municipality GIS service-gap layers, Veolia Djur disclosures, and
    2020-2026 residential construction norm estimates (zero synthetic demand).
    """
    target_date = f"{year}-12-31"
    marzes_out = []

    armstat_metrics = [
        "water_abstraction_mcm",
        "water_consumption_mcm",
        "water_transit_loss_mcm",
        "water_transit_loss_pct",
        "wastewater_discharge_mcm",
        "water_use_drinking_mcm",
        "water_use_industry_mcm",
        "water_use_agriculture_mcm",
    ]

    for feat in store.by_layer.get("admin", []):
        if ":adm1:" not in feat.id:
            continue
        obs = store.observations_for([feat.id])
        obs_year = obs[obs["timestamp"] == target_date] if not obs.empty else obs
        vals: dict[str, float | None] = {}
        for m in armstat_metrics:
            sub = obs_year[obs_year["metric"] == m] if not obs_year.empty else obs_year
            if not sub.empty and not sub["value"].isna().all():
                vals[m] = round(float(sub["value"].iloc[-1]), 2)
            else:
                vals[m] = None
        if vals["water_transit_loss_pct"] is None and vals["water_abstraction_mcm"] and vals["water_transit_loss_mcm"] is not None:
            vals["water_transit_loss_pct"] = round(
                (vals["water_transit_loss_mcm"] / vals["water_abstraction_mcm"]) * 100.0, 2
            )

        loss_pct = vals["water_transit_loss_pct"]
        if loss_pct is None:
            stress_tier = "unknown"
        elif loss_pct >= 40.0:
            stress_tier = "critical_loss"
        elif loss_pct >= 25.0:
            stress_tier = "high_loss"
        else:
            stress_tier = "moderate_loss"

        marzes_out.append({
            "feature_id": feat.id,
            "name": feat.name,
            "name_hy": feat.name_hy,
            "year": year,
            **vals,
            "stress_tier": stress_tier,
            "source_id": "src-armstat-water",
        })

    marzes_out.sort(key=lambda x: -(x["water_transit_loss_pct"] or -1.0))

    # Yerevan district cutoff-risk & demand profile
    res_summary = analyze_residential_water_pressure(store)
    res_by_district = {b["district_id"]: b for b in res_summary["by_district"] if b["district_id"]}

    # Count unsewered / unconnected service-gap polygons per district from Yerevan GIS
    unsewered_utils = [
        u for u in store.by_layer.get("utilities", [])
        if "unsewered" in str(u.properties.get("subtype", ""))
        or "unconnected" in str(u.properties.get("subtype", ""))
    ]

    districts_out = []
    for dist in store.by_layer.get("districts", []):
        profile = DISTRICT_CUTOFF_PROFILE.get(dist.id, {})
        d_hy = dist.name_hy or dist.name
        # Match Cadastre permit rows whose Armenian intake_location mentions this district
        permit_rows = [
            p for p in store.permits.values()
            if d_hy and d_hy.lower() in (p.intake_location or "").lower()
        ]
        permitted_abst_m3 = round(
            sum(float(p.permitted_abstraction_m3_year or 0.0) for p in permit_rows), 1
        )
        d_geom = store.metric_geometry(dist.id)
        service_gap_count = 0
        if d_geom is not None:
            for u in unsewered_utils:
                u_geom = store.metric_geometry(u.id)
                if u_geom is not None and d_geom.intersects(u_geom):
                    service_gap_count += 1

        rb = res_by_district.get(dist.id, {})
        districts_out.append({
            "feature_id": dist.id,
            "name_en": profile.get("name_en", dist.name),
            "name_hy": d_hy,
            "cutoff_risk_level": profile.get("cutoff_risk_level", "moderate"),
            "scheduled_2026_restriction": profile.get("scheduled_2026_restriction"),
            "cutoff_driver": profile.get("driver"),
            "residential_developments_count": rb.get("development_count", 0),
            "residential_apartments_est": rb.get("total_apartments_est", 0),
            "residential_residents_est": rb.get("total_planned_residents_est", 0),
            "residential_demand_norm_m3_year": rb.get("total_water_demand_norm_m3_year", 0.0),
            "residential_demand_norm_mcm_year": rb.get("total_water_demand_norm_mcm_year", 0.0),
            "residential_demand_norm_l_s": rb.get("total_water_demand_norm_l_s", 0.0),
            "cadastre_permit_rows": len(permit_rows),
            "cadastre_permitted_abstraction_m3_year": permitted_abst_m3,
            "sewerage_service_gap_polygons": service_gap_count,
            "notable_developments": rb.get("developments", []),
        })

    districts_out.sort(
        key=lambda x: (
            -RISK_ORDER.get(x["cutoff_risk_level"], 0),
            -x["residential_demand_norm_m3_year"],
            -x["cadastre_permitted_abstraction_m3_year"],
        )
    )

    total_abst = round(sum(m["water_abstraction_mcm"] or 0.0 for m in marzes_out), 1)
    total_loss = round(sum(m["water_transit_loss_mcm"] or 0.0 for m in marzes_out), 1)
    national_loss_pct = round((total_loss / total_abst) * 100.0, 1) if total_abst > 0 else None

    return {
        "operation": "analyze_water_losses_and_stress",
        "year": year,
        "status": "official_and_norm_derived",
        "national_summary": {
            "total_marz_abstraction_mcm": total_abst,
            "total_marz_transit_loss_mcm": total_loss,
            "marz_reported_transit_loss_pct": national_loss_pct,
            "veolia_system_nrw_context_pct": 70.0,
            "highest_loss_marz": marzes_out[0]["name"] if marzes_out else None,
            "highest_loss_marz_pct": marzes_out[0]["water_transit_loss_pct"] if marzes_out else None,
            "highest_abstraction_marz": max(
                marzes_out, key=lambda m: m["water_abstraction_mcm"] or 0.0
            )["name"] if marzes_out else None,
            "highest_residential_demand_district": (
                max(districts_out, key=lambda d: d["residential_demand_norm_m3_year"])["name_en"]
                if districts_out else None
            ),
        },
        "marzes": marzes_out,
        "yerevan_districts": districts_out,
        "source_ids": [
            "src-armstat-water",
            "src-swcadastre-permits",
            "src-yerevan-gis",
            "src-yerevan-residential-permits",
            "src-veolia-psrc-disclosures",
        ],
        "limitations": [
            "Marz abstraction, consumption, and transit losses are official Armstat 2023 reported statistics (not real-time metering).",
            "Yerevan residential development water demand uses SNiP 2.04.02-84 engineering norms (200 L/capita/day), not metered billing data.",
            "Cadastre permit totals are legally licensed maxima matched by Armenian district text, not actual groundwater abstraction.",
            "Veolia Djur's Feb 2026 17-hour May-Sep restriction schedule was averted in July 2026 via emergency capital works, and is used here as an official vulnerability indicator.",
        ],
    }
