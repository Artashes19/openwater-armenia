#!/usr/bin/env python3
"""Build the typed, provenance-backed entity_relations.json graph for OpenWater Armenia.

Connects:
1. Natural hydrological flow:
   - reach -> reach (`flows_into`, topological from HydroRIVERS NEXT_DOWN)
   - reservoir / lake -> outflow reaches & downstream named rivers (`feeds`, topological)
   - upstream tributaries / rivers -> lake / reservoir (`drains_to`, topological)
2. Official inter-basin & regulated water transfers:
   - Kechut Reservoir -> Lake Sevan (`transfers_to`, Arpa-Sevan tunnel, official Cadastre)
   - Lake Sevan -> Hrazdan River (`feeds`, official Cadastre release outflow)
3. Administrative containment (`located_in`, spatial_contained):
   - rivers, lakes, reservoirs, gauges, settlements -> Marz (`admin:adm1:*`)
   - residential developments & permit holder candidates -> Yerevan District (`district:*`)
4. Urban water infrastructure links (`served_near_infrastructure`, spatial_proximity):
   - residential developments -> nearest Yerevan Municipality water-supply conduits/reservoirs
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from shapely.geometry import Point, shape
from shapely.ops import transform as shapely_transform
from pyproj import Transformer

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from openwater.config import GEOGRAPHIC_CRS, METRIC_CRS
from openwater.datastore import DataStore

SEED_DIR = REPO_ROOT / "data" / "seed"
_TO_METRIC = Transformer.from_crs(GEOGRAPHIC_CRS, METRIC_CRS, always_xy=True)


def _rel_id(from_id: str, to_id: str, rel_type: str) -> str:
    raw = "\x1f".join((from_id, to_id, rel_type))
    return "rel:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _last_point(geom: Any) -> Point | None:
    if geom.geom_type == "LineString" and len(geom.coords) >= 2:
        return Point(geom.coords[-1])
    if geom.geom_type == "MultiLineString" and not geom.is_empty:
        return Point(list(geom.geoms)[-1].coords[-1])
    return None


def main() -> None:
    store = DataStore(seed_dir=SEED_DIR)
    relations: dict[str, dict[str, Any]] = {}

    def add_rel(
        from_id: str,
        to_id: str,
        relation_type: str,
        link_method: str,
        source_id: str,
        *,
        confidence: float = 1.0,
        quantity: float | None = None,
        share_pct: float | None = None,
        unit: str | None = None,
        period: str | None = None,
        notes: str | None = None,
        source_url: str | None = None,
    ) -> None:
        if from_id == to_id:
            return
        if from_id not in store.features or to_id not in store.features:
            return
        rid = _rel_id(from_id, to_id, relation_type)
        src = store.source(source_id)
        relations[rid] = {
            "id": rid,
            "from_entity_id": from_id,
            "to_entity_id": to_id,
            "relation_type": relation_type,
            "link_method": link_method,
            "confidence": round(confidence, 3),
            "quantity": quantity,
            "share_pct": share_pct,
            "unit": unit,
            "period": period,
            "notes": notes,
            "source_id": source_id,
            "source_url": source_url or (src.url if src else None),
        }

    # 1. Reach -> Reach natural flow topology (HydroRIVERS NEXT_DOWN)
    for reach_id, down_id in store.next_down.items():
        reach = store.feature(reach_id)
        q = reach.properties.get("discharge_avg_m3s") if reach else None
        add_rel(
            reach_id,
            down_id,
            "flows_into",
            "topological",
            "src-hydrorivers",
            confidence=1.0,
            quantity=float(q) if q is not None else None,
            unit="m3/s" if q is not None else None,
            notes="HydroRIVERS NEXT_DOWN hydrological flow link (WaterGAP long-term average discharge).",
        )

    # 2. Official inter-basin & major managed transfers (State Water Cadastre)
    sevan_id = "lake:lake-sevan:36956"
    kechut_id = "reservoir:kechut-reservoir:79289845"
    hrazdan_id = "river:hrazdan"
    arpa_id = "river:arpa"

    # Pull latest official Cadastre transfer/release volumes if present
    sevan_inflow = store.observations_for([sevan_id], "tunnel_inflow_mcm")
    latest_inflow = (
        float(sevan_inflow.dropna(subset=["value"]).sort_values("timestamp").iloc[-1]["value"])
        if not sevan_inflow.empty and not sevan_inflow["value"].isna().all()
        else None
    )
    sevan_release = store.observations_for([sevan_id], "release_mcm")
    latest_release = (
        float(sevan_release.dropna(subset=["value"]).sort_values("timestamp").iloc[-1]["value"])
        if not sevan_release.empty and not sevan_release["value"].isna().all()
        else None
    )

    add_rel(
        kechut_id,
        sevan_id,
        "transfers_to",
        "official_explicit",
        "src-swcadastre-sevan",
        confidence=1.0,
        quantity=latest_inflow,
        unit="mln m3/yr" if latest_inflow is not None else None,
        period="latest annual official",
        notes="Arpa-Sevan 48.3 km inter-basin water transfer tunnel delivering water from Kechut Reservoir into Lake Sevan.",
    )
    add_rel(
        arpa_id,
        kechut_id,
        "feeds",
        "official_explicit",
        "src-swcadastre-sevan",
        confidence=1.0,
        notes="Arpa River feeds Kechut Reservoir (intake point for Arpa-Sevan tunnel).",
    )
    add_rel(
        sevan_id,
        hrazdan_id,
        "feeds",
        "official_explicit",
        "src-swcadastre-sevan",
        confidence=1.0,
        quantity=latest_release,
        unit="mln m3/yr" if latest_release is not None else None,
        period="latest annual official",
        notes="Official Lake Sevan regulated outflow into the Hrazdan River cascade (hydropower & Ararat valley irrigation).",
    )

    # Official major irrigation canal corridors (Sevan-Hrazdan / Arzni-Shamiram / Artashat / Lower Hrazdan)
    for target_marz, canal_note, q_m3s in [
        ("admin:adm1:kotayk", "Arzni-Shamiram main canal (~92 km, 18-25 m3/s head capacity) diverts Hrazdan River water to irrigate Kotayk, Aragatsotn, and Armavir.", 20.0),
        ("admin:adm1:aragatsotn", "Arzni-Shamiram main canal irrigates western Aragatsotn agricultural lands from the Hrazdan cascade.", 18.0),
        ("admin:adm1:armavir", "Lower Hrazdan (Nerkin Hrazdan) canal (~51 km, ~14 m3/s head capacity) & Arzni-Shamiram canal irrigate ~11,000+ ha in Armavir/Etchmiadzin.", 14.0),
        ("admin:adm1:ararat", "Artashat main canal diverts Hrazdan River water across Ararat Valley agricultural lands.", None),
    ]:
        add_rel(
            hrazdan_id,
            target_marz,
            "irrigates",
            "official_explicit",
            "src-swcadastre-sevan",
            confidence=0.95,
            quantity=q_m3s,
            unit="m3/s" if q_m3s else None,
            notes=canal_note,
        )

    # Official Veolia Djur Yerevan drinking-water trunk supply corridors (source basin/reservoir -> Yerevan districts)
    aparan_res = "reservoir:aparan-reservoir:13150804"
    azat_river = "river:azat"
    kotayk_marz = "admin:adm1:kotayk"
    for src_ent, dist_id, note in [
        (aparan_res, "district:yerevan:01-001", "Aparan-Yerevan gravity/transmission system supplies northwestern Yerevan (Ajapnyak)."),
        (aparan_res, "district:yerevan:01-007", "Aparan-Yerevan western trunk network & municipal distribution ring supply Malatia-Sebastia."),
        (aparan_res, "district:yerevan:01-004", "Aparan-Yerevan gravity/transmission system supplies Davtashen plateau."),
        (aparan_res, "district:yerevan:01-003", "Aparan & Arzakan northern trunk systems supply Arabkir."),
        (azat_river, "district:yerevan:01-006", "Garni (Azat basin) spring aqueduct supplies central Kentron."),
        (azat_river, "district:yerevan:01-011", "Garni (Azat basin) southern aqueduct supplies Shengavit (incl. Bedeck Shengavit & Sahakyanshin corridors)."),
        (azat_river, "district:yerevan:01-005", "Garni (Azat basin) southern aqueduct supplies Erebuni."),
        (azat_river, "district:yerevan:01-010", "Garni (Azat basin) southern tail-end distribution supplies Nubarashen."),
        (kotayk_marz, "district:yerevan:01-008", "Katnaghbyur (Kotayk) trunk aqueduct is the primary single-source feeder for high-elevation Nor Nork."),
        (kotayk_marz, "district:yerevan:01-009", "Katnaghbyur (Kotayk) trunk aqueduct supplies hillside Nork-Marash."),
        (kotayk_marz, "district:yerevan:01-012", "Katnaghbyur & Arzakan (Kotayk) trunk mains supply Kanaker-Zeytun plateau."),
        (kotayk_marz, "district:yerevan:01-002", "Katnaghbyur/Arzakan northeastern Kotayk trunk lines supply Avan."),
    ]:
        add_rel(
            src_ent,
            dist_id,
            "supplies_drinking_water",
            "official_explicit",
            "src-veolia-psrc-disclosures",
            confidence=0.95,
            notes=note,
        )

    # 3. Reservoirs & Lakes <-> Intersecting / Nearby Rivers & Reaches
    reaches = store.by_layer.get("reaches", [])
    rivers = store.by_layer.get("rivers", [])

    for wb in store.by_layer.get("reservoirs", []) + store.by_layer.get("lakes", []):
        wb_metric = store.metric_geometry(wb.id)
        if wb_metric is None:
            continue
        # Connect touching reaches (inflows vs outflows)
        for reach in reaches:
            r_geom = store.metric_geometry(reach.id)
            if r_geom is None or not wb_metric.intersects(r_geom):
                continue
            last_pt = _last_point(r_geom)
            q = reach.properties.get("discharge_avg_m3s")
            if last_pt is not None and wb_metric.contains(last_pt):
                add_rel(
                    reach.id,
                    wb.id,
                    "drains_to",
                    "topological",
                    "src-hydrorivers",
                    confidence=0.95,
                    quantity=float(q) if q is not None else None,
                    unit="m3/s" if q is not None else None,
                    notes=f"HydroRIVERS reach terminating inside {wb.name}.",
                )
            else:
                add_rel(
                    wb.id,
                    reach.id,
                    "feeds",
                    "topological",
                    "src-hydrorivers",
                    confidence=0.95,
                    quantity=float(q) if q is not None else None,
                    unit="m3/s" if q is not None else None,
                    notes=f"HydroRIVERS outflow reach leaving {wb.name}.",
                )

        # Connect intersecting or adjacent (<300 m) named OSM rivers
        wb_buf = wb_metric.buffer(300.0)
        for river in rivers:
            rv_geom = store.metric_geometry(river.id)
            if rv_geom is None or not wb_buf.intersects(rv_geom):
                continue
            if wb.kind == "reservoir":
                add_rel(
                    wb.id,
                    river.id,
                    "connected_river",
                    "spatial_proximity",
                    "src-osm-waterbodies",
                    confidence=0.9,
                    notes=f"{river.name} intersects or passes within 300 m of {wb.name}.",
                )
            elif wb.id == sevan_id:
                if river.id != hrazdan_id:
                    add_rel(
                        river.id,
                        sevan_id,
                        "drains_to",
                        "spatial_proximity",
                        "src-osm-rivers",
                        confidence=0.9,
                        notes=f"Named river terminating at Lake Sevan shoreline.",
                    )

    # 4. Administrative containment (`located_in`) for rivers, lakes, reservoirs, gauges, settlements
    marzes = [
        f for f in store.by_layer.get("admin", [])
        if str(f.properties.get("admin_level")) == "ADM1" or ":adm1:" in f.id
    ]
    marz_geoms = [(m, store.metric_geometry(m.id)) for m in marzes]

    for layer_name in ("rivers", "lakes", "reservoirs", "gauges"):
        for feat in store.by_layer.get(layer_name, []):
            f_geom = store.metric_geometry(feat.id)
            if f_geom is None:
                continue
            for marz, m_geom in marz_geoms:
                if m_geom is not None and m_geom.intersects(f_geom):
                    add_rel(
                        feat.id,
                        marz.id,
                        "located_in",
                        "spatial_contained",
                        "src-geoboundaries-adm1",
                        confidence=1.0,
                        notes=f"{feat.name} intersects {marz.name} marz.",
                    )

    for settlement in store.by_layer.get("settlements", []):
        m_id = settlement.properties.get("marz_feature_id")
        if m_id and m_id in store.features:
            add_rel(
                settlement.id,
                m_id,
                "located_in",
                "spatial_contained",
                "src-osm-settlements",
                confidence=1.0,
            )

    # 5. Yerevan Districts -> Yerevan Marz; Residential Developments & Permit Candidates -> Districts & Water Supply Infrastructure
    yerevan_marz = "admin:adm1:yerevan"
    districts = store.by_layer.get("districts", [])
    district_geoms = [(d, store.metric_geometry(d.id)) for d in districts]
    for d in districts:
        add_rel(
            d.id,
            yerevan_marz,
            "located_in",
            "official_explicit",
            "src-yerevan-gis",
            confidence=1.0,
            notes="Yerevan administrative district.",
        )

    water_supply_utils = [
        u for u in store.by_layer.get("utilities", [])
        if "water_supply" in str(u.properties.get("subtype", ""))
        or "reservoir" in str(u.properties.get("subtype", ""))
        or "conduit" in str(u.properties.get("subtype", ""))
    ]

    for dev in store.by_layer.get("residential_permits", []):
        d_id = dev.properties.get("district_id")
        demand = dev.properties.get("water_demand_norm_m3_year")
        if d_id and d_id in store.features:
            add_rel(
                dev.id,
                d_id,
                "located_in",
                "spatial_contained",
                "src-yerevan-residential-permits",
                confidence=1.0,
                quantity=float(demand) if demand is not None else None,
                unit="m3/yr (norm est)" if demand is not None else None,
                period=f"permitted {dev.properties.get('permit_year')}",
                notes=f"Residential development in {dev.properties.get('district_name')}; cutoff risk: {dev.properties.get('cutoff_risk_level')}.",
                source_url=dev.source_url,
            )
        # Connect to nearest Yerevan water supply conduit/reservoir within 3 km
        dev_geom = store.metric_geometry(dev.id)
        if dev_geom is not None and water_supply_utils:
            nearest = sorted(
                (
                    (dev_geom.distance(store.metric_geometry(u.id)), u)
                    for u in water_supply_utils
                    if store.metric_geometry(u.id) is not None
                ),
                key=lambda x: x[0],
            )[:2]
            for dist_m, util in nearest:
                if dist_m <= 3500.0:
                    add_rel(
                        util.id,
                        dev.id,
                        "nearby_supply_infrastructure",
                        "spatial_proximity",
                        "src-yerevan-gis",
                        confidence=0.75,
                        quantity=round(dist_m, 1),
                        unit="m",
                        notes=f"Yerevan general-plan water supply feature ({util.name}) located {dist_m:.0f} m from {dev.name} (planning schematic, not verified pipe tie-in).",
                    )

    for ploc in store.by_layer.get("permit_locations", []):
        p_geom = store.metric_geometry(ploc.id)
        if p_geom is None:
            continue
        for d, d_geom in district_geoms:
            if d_geom is not None and d_geom.contains(p_geom):
                add_rel(
                    ploc.id,
                    d.id,
                    "located_in",
                    "spatial_contained",
                    "src-osm-permit-holder-locations",
                    confidence=0.85,
                    notes="Candidate permit-holder facility premise inside Yerevan district (not a verified well/intake).",
                )
                break

    out = list(relations.values())
    (SEED_DIR / "entity_relations.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    by_type: dict[str, int] = {}
    for r in out:
        by_type[r["relation_type"]] = by_type.get(r["relation_type"], 0) + 1
    print(f"Built {len(out)} entity relations: {by_type}")


if __name__ == "__main__":
    main()
