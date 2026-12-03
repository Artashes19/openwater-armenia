"""HTTP API for OpenWater Armenia.

Serves PostgreSQL/PostGIS layers (both GeoJSON and native ST_AsMVT vector tiles),
entity details with per-entity deep source links, typed entity relations,
official water-loss & residential water-pressure analytics, gated open-data
exports, deterministic tools (/api/tools/*), and the grounded investigative
LLM agent (/api/ask with per-IP rate limiting).
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import AgentError, AgentResponse, DeepSeekAgent
from .config import get_settings
from .context import MapContext, resolve_region
from .datastore import get_store
from .demo import DEMO_QUESTIONS, DEMO_REGION
from .scenario import water_balance
from .tools import governance, permits, registry, relations, spatial, timeseries, urban_water

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("openwater")

app = FastAPI(title="OpenWater Armenia", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Simple in-process sliding-window per-IP rate limiter for /api/ask
_ASK_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def _enforce_ask_rate_limit(client_ip: str, limit_per_min: int) -> None:
    if limit_per_min <= 0:
        return
    now = time.monotonic()
    bucket = _ASK_BUCKETS[client_ip]
    while bucket and now - bucket[0] > 60.0:
        bucket.popleft()
    if len(bucket) >= limit_per_min:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded ({limit_per_min} /api/ask requests per minute).",
        )
    bucket.append(now)


class AskRequest(BaseModel):
    question: str
    context: MapContext = Field(default_factory=MapContext)
    official_only: bool = False


@app.get("/api/health")
def health() -> dict[str, Any]:
    settings = get_settings()
    store = get_store()
    return {
        "status": "ok",
        "data": store.stats(),
        "agent": {
            "configured": settings.agent_configured,
            "model": settings.deepseek_model,
            "base_url": settings.deepseek_base_url,
            "rate_limit_per_min": settings.ask_rate_limit_per_min,
        },
        "database": {
            "mode": store.backend_mode,
            "postgis_configured": settings.postgis_enabled,
        },
        "data_root": str(settings.data_root),
    }


@app.get("/api/layers")
def layers() -> dict[str, Any]:
    store = get_store()
    out = []
    for name, features in store.by_layer.items():
        source_ids = sorted({f.source_id for f in features})
        official_count = sum(1 for f in features if store.is_official_feature(f))
        redistributable = all(
            (store.source(sid).redistributable if store.source(sid) else True)
            for sid in source_ids
        ) if source_ids else True
        out.append({
            "name": name,
            "feature_count": len(features),
            "official_count": official_count,
            "kinds": sorted({f.kind for f in features}),
            "source_ids": source_ids,
            "redistributable": redistributable,
            "mvt_available": store.backend_mode == "postgis",
        })
    return {"layers": out}


@app.get("/api/layers/{layer}")
def layer_geojson(
    layer: str,
    official_only: bool = Query(default=False),
) -> dict[str, Any]:
    store = get_store()
    if layer not in store.by_layer:
        raise HTTPException(status_code=404, detail=f"Unknown layer '{layer}'.")
    feats = store.by_layer[layer]
    if official_only:
        feats = [f for f in feats if store.is_official_feature(f)]
    return {
        "type": "FeatureCollection",
        "features": [f.to_geojson() for f in feats],
    }


@app.get("/api/tiles/{layer}/{z}/{x}/{y}.pbf")
def layer_mvt_tile(
    layer: str,
    z: int,
    x: int,
    y: int,
    official_only: bool = Query(default=False),
) -> Response:
    """Serve native PostGIS Mapbox Vector Tiles (ST_AsMVT)."""
    store = get_store()
    if layer not in store.by_layer:
        raise HTTPException(status_code=404, detail=f"Unknown layer '{layer}'.")
    tile = store.mvt_tile(layer, z, x, y, official_only=official_only)
    return Response(
        content=tile,
        media_type="application/vnd.mapbox-vector-tile",
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/api/search")
def search_entities(
    q: str = Query(min_length=1, max_length=120),
    official_only: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    """Bilingual EN + HY search across all mapped entities."""
    store = get_store()
    needle = q.strip().lower()
    matches = []
    for feat in store.features.values():
        if official_only and not store.is_official_feature(feat):
            continue
        hay = " ".join(
            str(v)
            for v in (
                feat.name,
                feat.name_hy or "",
                feat.id,
                feat.properties.get("address", ""),
                feat.properties.get("district_name", ""),
                feat.properties.get("developer", ""),
                feat.properties.get("marz", ""),
            )
            if v
        ).lower()
        if needle not in hay:
            continue
        geom = store.geometry(feat.id)
        centroid = [round(geom.centroid.x, 5), round(geom.centroid.y, 5)] if geom else None
        bbox = [round(v, 5) for v in geom.bounds] if geom else None
        exact_boost = 0 if (feat.name.lower().startswith(needle) or (feat.name_hy or "").lower().startswith(needle)) else 1
        matches.append((
            exact_boost,
            0 if feat.layer in {"lakes", "reservoirs", "rivers", "residential_permits", "districts", "admin"} else 1,
            feat.name.lower(),
            {
                "id": feat.id,
                "name": feat.name,
                "name_hy": feat.name_hy,
                "layer": feat.layer,
                "kind": feat.kind,
                "status": feat.status,
                "trust_tier": feat.trust_tier,
                "source_id": feat.source_id,
                "source_url": feat.source_url,
                "centroid": centroid,
                "bbox": bbox,
            },
        ))
    matches.sort(key=lambda item: (item[0], item[1], item[2]))
    results = [m[3] for m in matches[:limit]]
    return {"query": q, "count": len(matches), "returned": len(results), "results": results}


@app.get("/api/features/{feature_id:path}/observations")
def feature_observations(
    feature_id: str,
    metric: str | None = Query(default=None),
    official_only: bool = Query(default=False),
) -> dict[str, Any]:
    store = get_store()
    if store.feature(feature_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown feature '{feature_id}'.")
    frame = store.observations_for([feature_id], metric, official_only=official_only)
    records = [
        {
            "record_id": row.record_id,
            "timestamp": row.timestamp.date().isoformat(),
            "metric": row.metric,
            "value": None if row.value != row.value else round(float(row.value), 4),
            "unit": row.unit,
            "status": row.status,
            "source_id": row.source_id,
        }
        for row in frame.itertuples()
    ]
    return {
        "feature_id": feature_id,
        "metric": metric,
        "count": len(records),
        "missing_values": sum(1 for r in records if r["value"] is None),
        "observations": records,
    }


@app.get("/api/features/{feature_id:path}/relations")
def feature_relations(
    feature_id: str,
    direction: str = Query(default="both"),
    max_depth: int = Query(default=2, ge=1, le=5),
    official_only: bool = Query(default=False),
) -> dict[str, Any]:
    store = get_store()
    result = relations.trace_entity_relations(
        store,
        entity_id=feature_id,
        direction=direction,
        max_depth=max_depth,
        official_only=official_only,
    )
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.get("/api/features/{feature_id:path}/dossier")
def feature_dossier(
    feature_id: str,
    official_only: bool = Query(default=False),
) -> dict[str, Any]:
    """Complete printable regulatory dossier for any spatial entity."""
    res = governance.build_entity_dossier(get_store(), feature_id, official_only=official_only)
    if "error" in res:
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@app.get("/api/features/{feature_id:path}")
def feature_detail(feature_id: str) -> dict[str, Any]:
    store = get_store()
    if store.feature(feature_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown feature '{feature_id}'.")
    return spatial.feature_details(store, [feature_id])


@app.get("/api/sources")
def sources() -> dict[str, Any]:
    store = get_store()
    return {"sources": [s.model_dump(mode="json") for s in store.sources.values()]}


@app.get("/api/metrics")
def metrics() -> dict[str, Any]:
    store = get_store()
    return {"metrics": [m.model_dump(mode="json") for m in store.metrics.values()]}


@app.get("/api/permits")
def permit_search(
    holder_query: str | None = Query(default=None),
    purpose_query: str | None = Query(default=None),
    resource_type_query: str | None = Query(default=None),
    active_on: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    result = permits.search_permits(
        get_store(),
        holder_query=holder_query,
        purpose_query=purpose_query,
        resource_type_query=resource_type_query,
        active_on=active_on,
        limit=limit,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@app.get("/api/permits/summary")
def permit_summary(
    group_by: str = Query(default="purpose"),
    holder_query: str | None = Query(default=None),
    purpose_query: str | None = Query(default=None),
    resource_type_query: str | None = Query(default=None),
    active_on: str | None = Query(default=None),
) -> dict[str, Any]:
    result = permits.summarize_permits(
        get_store(),
        group_by=group_by,
        holder_query=holder_query,
        purpose_query=purpose_query,
        resource_type_query=resource_type_query,
        active_on=active_on,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@app.get("/api/permits/{permit_id}")
def permit_detail(permit_id: str) -> dict[str, Any]:
    store = get_store()
    permit = store.permit(permit_id)
    if permit is None:
        raise HTTPException(status_code=404, detail=f"Unknown permit '{permit_id}'.")
    source = store.source(permit.source_id)
    return {
        "permit": permit.model_dump(mode="json"),
        "source": source.model_dump(mode="json") if source else None,
    }


@app.get("/api/residential-developments")
def residential_developments(
    district_query: str | None = Query(default=None),
    min_year: int = Query(default=2020, ge=2000, le=2030),
    max_year: int = Query(default=2026, ge=2000, le=2030),
    cutoff_risk: str | None = Query(default=None),
) -> dict[str, Any]:
    return urban_water.analyze_residential_water_pressure(
        get_store(),
        district_query=district_query,
        min_year=min_year,
        max_year=max_year,
        cutoff_risk=cutoff_risk,
    )


class PermitImpactRequest(BaseModel):
    district: str
    apartments: int | None = None
    planned_residents: int | None = None
    commercial_factor: float = 1.0


@app.get("/api/water-losses")
def water_losses(year: int = Query(default=2023, ge=2019, le=2026)) -> dict[str, Any]:
    """Evidence-backed Armstat marz transit losses & Yerevan district cutoff risk."""
    return urban_water.analyze_water_losses_and_stress(get_store(), year=year)


@app.get("/api/water-ledger")
def water_ledger(
    year: int = Query(default=2023, ge=2019, le=2026),
    target_loss_pct: float = Query(default=25.0, ge=5.0, le=60.0),
    format: str = Query(default="json", pattern="^(json|csv)$"),
) -> Any:
    """Executive national/regional water balance, loss recovery potential, and district load ledger."""
    ledger = governance.build_water_ledger(get_store(), year=year, target_loss_pct=target_loss_pct)
    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "scope", "entity_id", "name", "year", "abstraction_mcm", "consumption_mcm",
            "transit_loss_mcm", "transit_loss_pct", "recoverable_at_target_mcm",
            "residential_developments", "residential_demand_norm_mcm_yr", "cutoff_risk_level",
            "primary_supply_sources",
        ])
        for m in ledger["marz_ledger"]:
            writer.writerow([
                "marz", m["feature_id"], m["name"], year,
                m.get("water_abstraction_mcm", ""), m.get("water_consumption_mcm", ""),
                m.get("water_transit_loss_mcm", ""), m.get("water_transit_loss_pct", ""),
                m.get("recoverable_at_target_mcm", ""), "", "", m.get("stress_tier", ""), "",
            ])
        for d in ledger["yerevan_districts"]:
            srcs = "; ".join(s["name"] for s in d.get("primary_supply_sources", []))
            writer.writerow([
                "yerevan_district", d["feature_id"], d["name_en"], year,
                "", "", "", "", "",
                d["residential_developments_count"], d["residential_demand_norm_mcm_year"],
                d["cutoff_risk_level"], srcs,
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="openwater_ledger_{year}.csv"'},
        )
    return ledger


@app.post("/api/simulate/permit-impact")
def simulate_permit_impact(req: PermitImpactRequest) -> dict[str, Any]:
    """Deterministic pre-permit SNiP water-load & cutoff-stress assessment for regulators."""
    res = governance.simulate_new_permit_impact(
        get_store(),
        district=req.district,
        apartments=req.apartments,
        planned_residents=req.planned_residents,
        commercial_factor=req.commercial_factor,
    )
    if "error" in res:
        raise HTTPException(status_code=400, detail=res["error"])
    return res


@app.get("/api/export/{layer}")
def export_layer(
    layer: str,
    format: str = Query(default="geojson", pattern="^(geojson|csv)$"),
    official_only: bool = Query(default=False),
) -> Response:
    """Export open-data layers with full citations & licenses.

    Layers sourced from portals without an explicit reuse license (such as
    Yerevan Municipality GIS) are served view-only and excluded from bulk export.
    """
    store = get_store()
    if layer not in store.by_layer:
        raise HTTPException(status_code=404, detail=f"Unknown layer '{layer}'.")

    feats = store.by_layer[layer]
    if official_only:
        feats = [f for f in feats if store.is_official_feature(f)]

    blocked_sources = sorted({
        f.source_id
        for f in feats
        if (src := store.source(f.source_id)) is not None and not src.redistributable
    })
    exportable = [
        f
        for f in feats
        if (src := store.source(f.source_id)) is None or src.redistributable
    ]
    if not exportable and blocked_sources:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Layer '{layer}' is view-only: source(s) {', '.join(blocked_sources)} "
                "publish no explicit reuse license and are excluded from bulk redistribution."
            ),
        )

    if format == "geojson":
        used_sources = sorted({f.source_id for f in exportable})
        payload = {
            "type": "FeatureCollection",
            "metadata": {
                "layer": layer,
                "official_only": official_only,
                "excluded_non_redistributable_sources": blocked_sources,
                "sources": [
                    store.source(sid).model_dump(mode="json")
                    for sid in used_sources
                    if store.source(sid) is not None
                ],
            },
            "features": [f.to_geojson() for f in exportable],
        }
        return Response(
            content=json.dumps(payload, ensure_ascii=False, indent=2),
            media_type="application/geo+json",
            headers={"Content-Disposition": f'attachment; filename="openwater_{layer}.geojson"'},
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "kind", "layer", "name", "name_hy", "status", "trust_tier",
        "source_id", "source_url", "document_ref", "license", "centroid_lon", "centroid_lat",
    ])
    for f in exportable:
        src = store.source(f.source_id)
        geom = store.geometry(f.id)
        lon = round(geom.centroid.x, 6) if geom else ""
        lat = round(geom.centroid.y, 6) if geom else ""
        writer.writerow([
            f.id, f.kind, f.layer, f.name, f.name_hy or "", f.status, f.trust_tier,
            f.source_id, f.source_url or (src.url if src else ""),
            f.document_ref or "", (src.license if src else "") or "", lon, lat,
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="openwater_{layer}.csv"'},
    )


@app.get("/api/demo")
def demo() -> dict[str, Any]:
    return {"region": DEMO_REGION, "questions": DEMO_QUESTIONS}


@app.get("/api/scenario/water-balance")
def scenario_water_balance(
    year: int = Query(default=2023),
    seed: str = Query(default="openwater-demo"),
) -> dict[str, Any]:
    """Deprecated MVP heuristic endpoint retained for backwards test compatibility.
    Production UI uses /api/water-losses (100% real Armstat + residential/Veolia data).
    """
    return water_balance(get_store(), year=year, seed=seed)


@app.post("/api/tools/{name}")
def run_tool(name: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Run one deterministic tool directly, without the model in the loop."""
    store = get_store()
    context = MapContext(**(payload.get("context") or {}))
    region = resolve_region(context, store)
    arguments = payload.get("arguments") or {}
    result = registry.dispatch(name, arguments, store, region, context.visible_layers)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@app.post("/api/ask")
async def ask(request: AskRequest, http_request: Request) -> StreamingResponse:
    """Run the grounded investigative agent with per-IP rate limiting."""
    settings = get_settings()
    client_ip = http_request.client.host if http_request.client else "unknown"
    _enforce_ask_rate_limit(client_ip, settings.ask_rate_limit_per_min)

    store = get_store()
    agent = DeepSeekAgent(store)

    question = request.question
    if request.official_only:
        question = (
            "[OFFICIAL SOURCES ONLY MODE: rely only on status='official' sources and "
            "explicitly note any gaps where only secondary data exists.]\n" + question
        )

    async def body() -> AsyncIterator[bytes]:
        task = asyncio.create_task(agent.ask(question, request.context))
        while True:
            done, _ = await asyncio.wait({task}, timeout=10)
            if done:
                break
            yield b" "
        try:
            answer = task.result()
        except AgentError as exc:
            log.warning("agent failed: %s", exc)
            yield json.dumps({"error": str(exc)}).encode()
            return
        yield answer.model_dump_json().encode()

    return StreamingResponse(body(), media_type="application/json")


# -- static frontend --------------------------------------------------------
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")
else:

    @app.get("/")
    def index_missing() -> JSONResponse:
        return JSONResponse(
            {
                "message": "Frontend not built.",
                "hint": "cd frontend && npm install && npm run build — "
                        "or run 'npm run dev' for the dev server on :5173.",
                "api": "/api/health",
            }
        )
