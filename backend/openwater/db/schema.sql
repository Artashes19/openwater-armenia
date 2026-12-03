-- OpenWater Armenia — Normalized PostgreSQL 16 + PostGIS 3.5 Schema
-- Enforces real foreign keys, spatial GIST indexes, per-entity/per-record
-- provenance links, ingestion batch auditability, and typed entity relations.

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    organization TEXT NOT NULL,
    url TEXT NOT NULL,
    retrieved_at DATE NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('official', 'secondary', 'derived', 'simulated')),
    trust_tier TEXT NOT NULL DEFAULT 'secondary'
        CHECK (trust_tier IN ('official', 'secondary_measured', 'secondary_modelled', 'secondary_geometry', 'derived')),
    license TEXT,
    redistributable BOOLEAN NOT NULL DEFAULT TRUE,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS metrics (
    key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    label_hy TEXT,
    unit TEXT NOT NULL,
    description TEXT NOT NULL,
    higher_is_better BOOLEAN,
    measurement_method TEXT
);

CREATE TABLE IF NOT EXISTS ingestion_batches (
    batch_id TEXT PRIMARY KEY,
    source_id TEXT REFERENCES sources(id) ON DELETE SET NULL,
    script_name TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    status TEXT NOT NULL CHECK (status IN ('running', 'committed', 'failed')),
    row_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    layer TEXT NOT NULL,
    name TEXT NOT NULL,
    name_hy TEXT,
    geom GEOMETRY(Geometry, 4326) NOT NULL,
    geom_metric GEOMETRY(Geometry, 32638) NOT NULL,
    source_id TEXT NOT NULL REFERENCES sources(id),
    status TEXT NOT NULL DEFAULT 'secondary'
        CHECK (status IN ('official', 'secondary', 'derived', 'simulated')),
    trust_tier TEXT NOT NULL DEFAULT 'secondary_geometry',
    upstream_id TEXT,
    source_url TEXT,
    document_ref TEXT,
    retrieved_at DATE,
    properties JSONB NOT NULL DEFAULT '{}'::jsonb,
    batch_id TEXT REFERENCES ingestion_batches(batch_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_entities_geom ON entities USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_entities_geom_metric ON entities USING GIST (geom_metric);
CREATE INDEX IF NOT EXISTS idx_entities_layer ON entities (layer);
CREATE INDEX IF NOT EXISTS idx_entities_kind ON entities (kind);
CREATE INDEX IF NOT EXISTS idx_entities_source ON entities (source_id);
CREATE INDEX IF NOT EXISTS idx_entities_status ON entities (status);
CREATE INDEX IF NOT EXISTS idx_entities_props ON entities USING GIN (properties);

CREATE TABLE IF NOT EXISTS observations (
    record_id TEXT PRIMARY KEY,
    feature_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    metric TEXT NOT NULL REFERENCES metrics(key),
    timestamp DATE NOT NULL,
    value DOUBLE PRECISION,
    unit TEXT NOT NULL,
    source_id TEXT NOT NULL REFERENCES sources(id),
    status TEXT NOT NULL CHECK (status IN ('official', 'secondary', 'derived', 'simulated')),
    trust_tier TEXT NOT NULL DEFAULT 'secondary_modelled',
    source_url TEXT,
    document_ref TEXT,
    batch_id TEXT REFERENCES ingestion_batches(batch_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_obs_feature_metric_ts ON observations (feature_id, metric, timestamp);
CREATE INDEX IF NOT EXISTS idx_obs_metric_ts ON observations (metric, timestamp);
CREATE INDEX IF NOT EXISTS idx_obs_source ON observations (source_id);
CREATE INDEX IF NOT EXISTS idx_obs_status ON observations (status);

CREATE TABLE IF NOT EXISTS permits (
    id TEXT PRIMARY KEY,
    permit_number TEXT NOT NULL,
    holder_name TEXT NOT NULL,
    permit_type TEXT NOT NULL,
    valid_from DATE,
    valid_to DATE,
    basin TEXT NOT NULL,
    intake_resource_name TEXT NOT NULL,
    intake_resource_type TEXT NOT NULL,
    intake_location TEXT NOT NULL,
    use_location TEXT,
    purpose TEXT NOT NULL,
    permitted_abstraction_m3_year DOUBLE PRECISION,
    permitted_abstraction_l_s DOUBLE PRECISION,
    discharge_resource_name TEXT,
    permitted_discharge_m3_year DOUBLE PRECISION,
    permitted_discharge_l_s DOUBLE PRECISION,
    location_precision TEXT NOT NULL
        CHECK (location_precision IN ('text_only', 'settlement_centroid', 'district_centroid', 'exact')),
    source_id TEXT NOT NULL REFERENCES sources(id),
    status TEXT NOT NULL CHECK (status IN ('official', 'secondary', 'derived', 'simulated')),
    source_url TEXT,
    retrieved_at DATE NOT NULL,
    batch_id TEXT REFERENCES ingestion_batches(batch_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_permits_purpose ON permits (purpose);
CREATE INDEX IF NOT EXISTS idx_permits_basin ON permits (basin);
CREATE INDEX IF NOT EXISTS idx_permits_source ON permits (source_id);

CREATE TABLE IF NOT EXISTS residential_developments (
    id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    name_en TEXT NOT NULL,
    name_hy TEXT,
    developer TEXT,
    district_id TEXT REFERENCES entities(id) ON DELETE SET NULL,
    district_name TEXT NOT NULL,
    address TEXT NOT NULL,
    permit_year INTEGER NOT NULL,
    permit_authority TEXT NOT NULL,
    buildings_count INTEGER,
    apartments_est INTEGER,
    planned_residents_est INTEGER,
    area_ha DOUBLE PRECISION,
    water_demand_norm_m3_year DOUBLE PRECISION,
    water_demand_norm_l_s DOUBLE PRECISION,
    demand_basis TEXT NOT NULL,
    cutoff_risk_level TEXT NOT NULL CHECK (cutoff_risk_level IN ('high', 'elevated', 'moderate', 'low')),
    cutoff_notes TEXT,
    source_id TEXT NOT NULL REFERENCES sources(id),
    source_url TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('official', 'secondary', 'derived', 'simulated')),
    retrieved_at DATE NOT NULL,
    batch_id TEXT REFERENCES ingestion_batches(batch_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_resdev_district ON residential_developments (district_id);
CREATE INDEX IF NOT EXISTS idx_resdev_year ON residential_developments (permit_year);
CREATE INDEX IF NOT EXISTS idx_resdev_cutoff ON residential_developments (cutoff_risk_level);

CREATE TABLE IF NOT EXISTS entity_relations (
    id TEXT PRIMARY KEY,
    from_entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    to_entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL,
    link_method TEXT NOT NULL
        CHECK (link_method IN ('official_explicit', 'topological', 'spatial_contained', 'spatial_proximity', 'text_matched')),
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    quantity DOUBLE PRECISION,
    share_pct DOUBLE PRECISION,
    unit TEXT,
    period TEXT,
    notes TEXT,
    source_id TEXT NOT NULL REFERENCES sources(id),
    source_url TEXT,
    batch_id TEXT REFERENCES ingestion_batches(batch_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_rel_from ON entity_relations (from_entity_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_rel_to ON entity_relations (to_entity_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_rel_type ON entity_relations (relation_type);
