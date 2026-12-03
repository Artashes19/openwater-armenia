"""PostgreSQL + PostGIS connection pool, migrations, and MVT vector tiles."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

_POOLS: dict[str, ConnectionPool] = {}


def get_pool(database_url: str) -> ConnectionPool:
    pool = _POOLS.get(database_url)
    if pool is None:
        pool = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            open=True,
        )
        _POOLS[database_url] = pool
    return pool


@contextmanager
def get_connection(database_url: str) -> Iterator[psycopg.Connection]:
    pool = get_pool(database_url)
    with pool.connection() as conn:
        yield conn


def check_postgis(database_url: str) -> dict[str, str]:
    """Verify PostgreSQL and PostGIS versions."""
    with get_connection(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version() AS pg, PostGIS_Version() AS postgis;")
            row = cur.fetchone() or {}
            return {
                "postgres": str(row.get("pg", "")),
                "postgis": str(row.get("postgis", "")),
            }


def apply_schema(database_url: str) -> None:
    """Apply the idempotent PostGIS schema DDL."""
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with psycopg.connect(database_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)


def record_batch(
    conn: psycopg.Connection,
    batch_id: str,
    script_name: str,
    source_id: str | None = None,
    row_count: int = 0,
    status: str = "committed",
    notes: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ingestion_batches
                (batch_id, source_id, script_name, started_at, completed_at, status, row_count, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (batch_id) DO UPDATE SET
                completed_at = EXCLUDED.completed_at,
                status = EXCLUDED.status,
                row_count = EXCLUDED.row_count,
                notes = EXCLUDED.notes
            """,
            (batch_id, source_id, script_name, now, now, status, row_count, notes),
        )


_POSTGIS_MVT_SUPPORTED: dict[str, bool] = {}


def _tile_bounds_3857(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """Web Mercator (EPSG:3857) bounding box for XYZ tile (z, x, y)."""
    origin = 20037508.342789244
    n = 2 ** z
    tile_size = (2.0 * origin) / n
    xmin = -origin + x * tile_size
    xmax = xmin + tile_size
    ymax = origin - y * tile_size
    ymin = ymax - tile_size
    return xmin, ymin, xmax, ymax


def _encode_mvt_python(
    database_url: str,
    layer: str,
    z: int,
    x: int,
    y: int,
    official_only: bool = False,
) -> bytes:
    """Query PostGIS spatially via ST_TileEnvelope and encode MVT PBF in Python."""
    import mapbox_vector_tile
    from shapely import wkb

    xmin, ymin, xmax, ymax = _tile_bounds_3857(z, x, y)
    status_clause = "AND e.status = 'official'" if official_only else ""
    sql = f"""
        WITH bounds AS (
            SELECT ST_TileEnvelope(%s, %s, %s) AS env
        )
        SELECT
            e.id,
            e.kind,
            e.layer,
            e.name,
            COALESCE(e.name_hy, '') AS name_hy,
            e.source_id,
            e.status,
            e.trust_tier,
            COALESCE(e.source_url, '') AS source_url,
            COALESCE(e.properties->>'subtype', '') AS subtype,
            COALESCE((e.properties->>'discharge_avg_m3s')::double precision, 0) AS discharge_avg_m3s,
            COALESCE((e.properties->>'stream_order')::integer, 1) AS stream_order,
            COALESCE(e.properties->>'cutoff_risk_level', '') AS cutoff_risk_level,
            COALESCE((e.properties->>'water_demand_norm_m3_year')::double precision, 0) AS water_demand_norm_m3_year,
            ST_AsBinary(ST_Transform(e.geom, 3857)) AS geom_wkb
        FROM entities e, bounds
        WHERE e.layer = %s
          {status_clause}
          AND ST_Intersects(ST_Transform(e.geom, 3857), bounds.env);
    """
    features = []
    with get_connection(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (z, x, y, layer))
            for row in cur.fetchall():
                raw = row.pop("geom_wkb", None)
                if not raw:
                    continue
                geom = wkb.loads(bytes(raw))
                if geom.is_empty:
                    continue
                features.append({"geometry": geom, "properties": row})
    if not features:
        return b""
    return mapbox_vector_tile.encode(
        [{"name": layer, "features": features}],
        default_options={"quantize_bounds": (xmin, ymin, xmax, ymax), "extents": 4096},
    )


def get_mvt_tile(
    database_url: str,
    layer: str,
    z: int,
    x: int,
    y: int,
    official_only: bool = False,
) -> bytes:
    """Generate a Mapbox Vector Tile (.pbf) from PostGIS (native ST_AsMVT with
    automatic Python MVT encoder fallback if PostGIS lacks protobuf-c)."""
    if z < 0 or z > 22:
        return b""
    if _POSTGIS_MVT_SUPPORTED.get(database_url) is False:
        return _encode_mvt_python(database_url, layer, z, x, y, official_only=official_only)

    status_clause = "AND e.status = 'official'" if official_only else ""
    sql = f"""
        WITH bounds AS (
            SELECT ST_TileEnvelope(%s, %s, %s) AS env
        ),
        mvtgeom AS (
            SELECT
                e.id,
                e.kind,
                e.layer,
                e.name,
                e.name_hy,
                e.source_id,
                e.status,
                e.trust_tier,
                e.source_url,
                COALESCE(e.properties->>'subtype', '') AS subtype,
                COALESCE((e.properties->>'discharge_avg_m3s')::double precision, 0) AS discharge_avg_m3s,
                COALESCE((e.properties->>'stream_order')::integer, 1) AS stream_order,
                COALESCE(e.properties->>'cutoff_risk_level', '') AS cutoff_risk_level,
                COALESCE((e.properties->>'water_demand_norm_m3_year')::double precision, 0) AS water_demand_norm_m3_year,
                ST_AsMVTGeom(
                    ST_Transform(e.geom, 3857),
                    bounds.env,
                    4096,
                    256,
                    true
                ) AS geom
            FROM entities e, bounds
            WHERE e.layer = %s
              {status_clause}
              AND ST_Intersects(ST_Transform(e.geom, 3857), bounds.env)
        )
        SELECT ST_AsMVT(mvtgeom.*, %s, 4096, 'geom') AS tile
        FROM mvtgeom
        WHERE geom IS NOT NULL;
    """
    try:
        with get_connection(database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (z, x, y, layer, layer))
                row = cur.fetchone()
                _POSTGIS_MVT_SUPPORTED[database_url] = True
                tile = row["tile"] if row else None
                return bytes(tile) if tile else b""
    except psycopg.errors.InternalError as exc:
        if "protobuf-c" in str(exc).lower():
            log.info("PostGIS lacks protobuf-c; using PostGIS spatial query + Python MVT encoder.")
            _POSTGIS_MVT_SUPPORTED[database_url] = False
            return _encode_mvt_python(database_url, layer, z, x, y, official_only=official_only)
        raise
