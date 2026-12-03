# OpenWater Armenia — Production Architecture & Implementation Plan

## Vision & Core Pillars
OpenWater Armenia connects publicly available water, climate, infrastructure, construction, and permit datasets into a centralized, traceable, LLM-powered water intelligence platform aimed at exposing Armenia's >50% water resource losses and supporting government and public water resource management.

1. **Trustworthiness of sources:** Every entity, observation, permit, and relation links to its upstream `source_id`, direct `source_url` / `document_ref`, trust tier, license, and retrieval date.
2. **Preciseness of data:** Full-resolution `EPSG:4326` geometries stored in PostgreSQL/PostGIS with metric computations in UTM Zone 38N (`EPSG:32638`) and strict null preservation (missing values are never coerced to zero).
3. **Completeness:** Broad ingestion of official Armenian registries (State Water Cadastre, Armstat, Ministry of Environment, Yerevan Municipality GIS, Veolia Djur / PSRC public disclosures) paired with trusted scientific/open datasets (NOAA GHCN, CHIRPS, ERA5-Land, cross-validated GloFAS, HydroRIVERS, UNEP/GRID hydrogeology, OpenStreetMap, 2020–2026 residential development records).
4. **Rich relational data:** Explicit typed `entity_relations` graph (`flows_into`, `drains_to`, `feeds`, `transfers_to`, `located_in`, `abstracts_from`, `discharges_to`, `cutoff_risk_in`) enabling multi-hop hydrological, infrastructure, permit, and water-waste tracking.

## Agreed Technical Architecture
- **Database:** PostgreSQL 16 + PostGIS 3.5 (`sources`, `metrics`, `ingestion_batches`, `entities`, `observations`, `permits`, `residential_developments`, `entity_relations`) with real foreign keys, GIST spatial indexes, and native `ST_AsMVT` vector tile generation.
- **Trust Tiers & MVP Cleanup:** Strict tiered provenance (`official`, `secondary`, `derived`; zero `simulated` data). Synthetic `/api/scenario/water-balance` heuristic heatmap and derived snapped `stations` are retired from production views and replaced by real Armstat transit-loss %, Veolia Djur cutoff-risk zones, and 2020–2026 residential apartment demand overlays. Global **"Official sources only"** filter across map, API, and agent.
- **ETL & Ingestion:** Modular idempotent CLI/scheduled pipelines per source with `ingestion_batches` audit logging and validation gates, plus drop-in parsers for official PDFs/XLSX/GeoJSON.
- **Investigative Grounded LLM Agent:** Server-side managed API key (OpenAI-compatible + native Gemini `generateContent`) with per-IP rate limiting. Two-part structured responses: strictly deterministic **Verified Facts** (zero model arithmetic, zero invented geometry) + clearly labeled **Analysis & Hypotheses** for multi-hop water-waste and cutoff-risk investigation.
- **Frontend:** Bilingual Armenian (`Հայ`) + English (`EN`) React + TypeScript + MapLibre GL app consuming PostGIS MVT vector tiles, featuring an Entity Inspector with clickable deep source links, interactive Relation/Flow Explorer, Water Stress & Residential Demand / Cutoff Risk overlay, CSV/GeoJSON export (respecting `redistributable=false` view-only gating), and multi-turn LLM chat.
- **Deployment:** Portable `docker-compose.yml` (PostGIS + FastAPI + React/Nginx) plus native PostgreSQL/PostGIS dev workflow for cluster execution.
