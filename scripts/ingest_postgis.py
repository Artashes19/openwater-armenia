#!/usr/bin/env python3
"""Ingest all verified seed snapshots into PostgreSQL + PostGIS with real foreign
keys, GIST spatial indexes, deep per-entity source links, and batch audit logs.

Usage:
    python scripts/ingest_postgis.py [--database-url postgresql://...]
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from openwater.config import get_settings
from openwater.datastore import DataStore
from openwater.db.database import apply_schema, check_postgis, record_batch


def ingest(database_url: str, seed_dir: Path) -> dict[str, int]:
    apply_schema(database_url)
    versions = check_postgis(database_url)
    print(f"Connected: PostGIS {versions['postgis']}")

    # Load normalized models from seed_dir (with deep source URL enrichment).
    store = DataStore(seed_dir=seed_dir, database_url=None)
    batch_id = "batch:" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            # 1. Sources
            for src in store.sources.values():
                cur.execute(
                    """
                    INSERT INTO sources
                        (id, name, organization, url, retrieved_at, status, trust_tier,
                         license, redistributable, notes)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        name = EXCLUDED.name,
                        organization = EXCLUDED.organization,
                        url = EXCLUDED.url,
                        retrieved_at = EXCLUDED.retrieved_at,
                        status = EXCLUDED.status,
                        trust_tier = EXCLUDED.trust_tier,
                        license = EXCLUDED.license,
                        redistributable = EXCLUDED.redistributable,
                        notes = EXCLUDED.notes
                    """,
                    (
                        src.id,
                        src.name,
                        src.organization,
                        src.url,
                        src.retrieved_at,
                        src.status,
                        src.trust_tier,
                        src.license,
                        src.redistributable,
                        src.notes,
                    ),
                )

            # 2. Metrics
            for m in store.metrics.values():
                cur.execute(
                    """
                    INSERT INTO metrics
                        (key, label, label_hy, unit, description, higher_is_better, measurement_method)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (key) DO UPDATE SET
                        label = EXCLUDED.label,
                        label_hy = EXCLUDED.label_hy,
                        unit = EXCLUDED.unit,
                        description = EXCLUDED.description,
                        higher_is_better = EXCLUDED.higher_is_better,
                        measurement_method = EXCLUDED.measurement_method
                    """,
                    (
                        m.key,
                        m.label,
                        m.label_hy,
                        m.unit,
                        m.description,
                        m.higher_is_better,
                        m.measurement_method,
                    ),
                )

            # Register batch before referencing it from child tables
            record_batch(
                conn,
                batch_id=batch_id,
                script_name="scripts/ingest_postgis.py",
                source_id=None,
                row_count=0,
                status="running",
                notes="Full normalized PostGIS snapshot ingestion.",
            )

            # 3. Entities (validate geometries & compute metric UTM 38N inside PostGIS)
            for feat in store.features.values():
                geom_str = json.dumps(feat.geometry)
                cur.execute(
                    """
                    INSERT INTO entities
                        (id, kind, layer, name, name_hy, geom, geom_metric,
                         source_id, status, trust_tier, upstream_id, source_url,
                         document_ref, retrieved_at, properties, batch_id)
                    VALUES (
                        %s, %s, %s, %s, %s,
                        ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)),
                        ST_Transform(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)), 32638),
                        %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        kind = EXCLUDED.kind,
                        layer = EXCLUDED.layer,
                        name = EXCLUDED.name,
                        name_hy = EXCLUDED.name_hy,
                        geom = EXCLUDED.geom,
                        geom_metric = EXCLUDED.geom_metric,
                        source_id = EXCLUDED.source_id,
                        status = EXCLUDED.status,
                        trust_tier = EXCLUDED.trust_tier,
                        upstream_id = EXCLUDED.upstream_id,
                        source_url = EXCLUDED.source_url,
                        document_ref = EXCLUDED.document_ref,
                        retrieved_at = EXCLUDED.retrieved_at,
                        properties = EXCLUDED.properties,
                        batch_id = EXCLUDED.batch_id
                    """,
                    (
                        feat.id,
                        feat.kind,
                        feat.layer,
                        feat.name,
                        feat.name_hy,
                        geom_str,
                        geom_str,
                        feat.source_id,
                        feat.status,
                        feat.trust_tier,
                        feat.upstream_id,
                        feat.source_url,
                        feat.document_ref,
                        feat.retrieved_at,
                        json.dumps(feat.properties, ensure_ascii=False),
                        batch_id,
                    ),
                )

            # 4. Observations — fast bulk load via TRUNCATE + COPY for 267k+ rows
            cur.execute("TRUNCATE TABLE observations;")
            if not store.observations.empty:
                source_urls = {sid: s.url for sid, s in store.sources.items()}
                source_tiers = {sid: s.trust_tier for sid, s in store.sources.items()}
                buf = io.StringIO()
                obs_count = 0
                for row in store.observations.itertuples(index=False):
                    if row.feature_id not in store.features or row.metric not in store.metrics:
                        continue
                    val = "" if (row.value != row.value) else f"{float(row.value):.6f}"
                    ts = row.timestamp.date().isoformat()
                    src_url = source_urls.get(row.source_id, "")
                    tier = source_tiers.get(row.source_id, "secondary_modelled")
                    buf.write(
                        f"{row.record_id}\t{row.feature_id}\t{row.metric}\t{ts}\t"
                        f"{val}\t{row.unit}\t{row.source_id}\t{row.status}\t"
                        f"{tier}\t{src_url}\t\t{batch_id}\n"
                    )
                    obs_count += 1
                buf.seek(0)
                with cur.copy(
                    "COPY observations (record_id, feature_id, metric, timestamp, value, unit, "
                    "source_id, status, trust_tier, source_url, document_ref, batch_id) "
                    "FROM STDIN WITH (FORMAT text, NULL '')"
                ) as copy:
                    while chunk := buf.read(65536):
                        copy.write(chunk)
            else:
                obs_count = 0

            # 5. Permits
            for p in store.permits.values():
                cur.execute(
                    """
                    INSERT INTO permits
                        (id, permit_number, holder_name, permit_type, valid_from, valid_to,
                         basin, intake_resource_name, intake_resource_type, intake_location,
                         use_location, purpose, permitted_abstraction_m3_year,
                         permitted_abstraction_l_s, discharge_resource_name,
                         permitted_discharge_m3_year, permitted_discharge_l_s,
                         location_precision, source_id, status, source_url, retrieved_at, batch_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        holder_name = EXCLUDED.holder_name,
                        valid_to = EXCLUDED.valid_to,
                        permitted_abstraction_m3_year = EXCLUDED.permitted_abstraction_m3_year,
                        permitted_discharge_m3_year = EXCLUDED.permitted_discharge_m3_year,
                        source_url = EXCLUDED.source_url,
                        batch_id = EXCLUDED.batch_id
                    """,
                    (
                        p.id, p.permit_number, p.holder_name, p.permit_type,
                        p.valid_from, p.valid_to, p.basin, p.intake_resource_name,
                        p.intake_resource_type, p.intake_location, p.use_location,
                        p.purpose, p.permitted_abstraction_m3_year,
                        p.permitted_abstraction_l_s, p.discharge_resource_name,
                        p.permitted_discharge_m3_year, p.permitted_discharge_l_s,
                        p.location_precision, p.source_id, p.status, p.source_url,
                        p.retrieved_at, batch_id,
                    ),
                )

            # 6. Residential developments
            for d in store.residential_developments.values():
                cur.execute(
                    """
                    INSERT INTO residential_developments
                        (id, entity_id, name_en, name_hy, developer, district_id, district_name,
                         address, permit_year, permit_authority, buildings_count, apartments_est,
                         planned_residents_est, area_ha, water_demand_norm_m3_year,
                         water_demand_norm_l_s, demand_basis, cutoff_risk_level, cutoff_notes,
                         source_id, source_url, status, retrieved_at, batch_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        apartments_est = EXCLUDED.apartments_est,
                        planned_residents_est = EXCLUDED.planned_residents_est,
                        water_demand_norm_m3_year = EXCLUDED.water_demand_norm_m3_year,
                        cutoff_risk_level = EXCLUDED.cutoff_risk_level,
                        cutoff_notes = EXCLUDED.cutoff_notes,
                        batch_id = EXCLUDED.batch_id
                    """,
                    (
                        d.id, d.entity_id, d.name_en, d.name_hy, d.developer,
                        d.district_id, d.district_name, d.address, d.permit_year,
                        d.permit_authority, d.buildings_count, d.apartments_est,
                        d.planned_residents_est, d.area_ha, d.water_demand_norm_m3_year,
                        d.water_demand_norm_l_s, d.demand_basis, d.cutoff_risk_level,
                        d.cutoff_notes, d.source_id, d.source_url, d.status,
                        d.retrieved_at, batch_id,
                    ),
                )

            # 7. Entity relations
            cur.execute("TRUNCATE TABLE entity_relations;")
            for rel in store.relations:
                cur.execute(
                    """
                    INSERT INTO entity_relations
                        (id, from_entity_id, to_entity_id, relation_type, link_method,
                         confidence, quantity, share_pct, unit, period, notes,
                         source_id, source_url, batch_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        rel.id, rel.from_entity_id, rel.to_entity_id, rel.relation_type,
                        rel.link_method, rel.confidence, rel.quantity, rel.share_pct,
                        rel.unit, rel.period, rel.notes, rel.source_id, rel.source_url,
                        batch_id,
                    ),
                )

            total_rows = (
                len(store.features)
                + obs_count
                + len(store.permits)
                + len(store.residential_developments)
                + len(store.relations)
            )
            record_batch(
                conn,
                batch_id=batch_id,
                script_name="scripts/ingest_postgis.py",
                source_id=None,
                row_count=total_rows,
                status="committed",
                notes=(
                    f"Committed {len(store.features)} entities, {obs_count} observations, "
                    f"{len(store.permits)} permits, {len(store.residential_developments)} residential devs, "
                    f"{len(store.relations)} relations."
                ),
            )
        conn.commit()

    counts = {
        "sources": len(store.sources),
        "metrics": len(store.metrics),
        "entities": len(store.features),
        "observations": obs_count,
        "permits": len(store.permits),
        "residential_developments": len(store.residential_developments),
        "relations": len(store.relations),
    }
    print("PostGIS ingestion complete:", json.dumps(counts, indent=2))
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest OpenWater Armenia into PostGIS.")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--seed-dir", default=None)
    args = parser.parse_args()

    settings = get_settings()
    db_url = args.database_url or settings.database_url
    if not db_url:
        raise SystemExit("DATABASE_URL is not set. Pass --database-url or set DATABASE_URL in .env.")
    seed_dir = Path(args.seed_dir) if args.seed_dir else settings.seed_dir
    ingest(db_url, seed_dir)


if __name__ == "__main__":
    main()
