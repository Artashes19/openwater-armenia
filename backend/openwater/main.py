"""HTTP API.

Layer and feature endpoints feed the map. /api/ask runs the agent. /api/tools/*
exposes the same deterministic functions the agent uses, which keeps the tools
testable and lets the UI run an analysis without spending a model call.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import AgentError, AgentResponse, DeepSeekAgent
from .config import get_settings
from .context import MapContext, resolve_region
from .datastore import get_store
from .demo import DEMO_QUESTIONS, DEMO_REGION
from .scenario import water_balance
from .tools import permits, registry, spatial, timeseries

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("openwater")

app = FastAPI(title="OpenWater Armenia", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AskRequest(BaseModel):
    question: str
    context: MapContext = Field(default_factory=MapContext)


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
        },
        "data_root": str(settings.data_root),
    }


@app.get("/api/layers")
def layers() -> dict[str, Any]:
    store = get_store()
    return {
        "layers": [
            {
                "name": name,
                "feature_count": len(features),
                "kinds": sorted({f.kind for f in features}),
                "source_ids": sorted({f.source_id for f in features}),
            }
            for name, features in store.by_layer.items()
        ]
    }


@app.get("/api/layers/{layer}")
def layer_geojson(layer: str) -> dict[str, Any]:
    store = get_store()
    if layer not in store.by_layer:
        raise HTTPException(status_code=404, detail=f"Unknown layer '{layer}'.")
    return {
        "type": "FeatureCollection",
        "features": [f.to_geojson() for f in store.by_layer[layer]],
    }


@app.get("/api/features/{feature_id:path}/observations")
def feature_observations(
    feature_id: str,
    metric: str | None = Query(default=None),
) -> dict[str, Any]:
    store = get_store()
    if store.feature(feature_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown feature '{feature_id}'.")
    frame = store.observations_for([feature_id], metric)
    records = [
        {
            "record_id": row.record_id,
            "timestamp": row.timestamp.date().isoformat(),
            "metric": row.metric,
            # NaN is not valid JSON; a missing value stays explicitly null.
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


@app.get("/api/demo")
def demo() -> dict[str, Any]:
    return {"region": DEMO_REGION, "questions": DEMO_QUESTIONS}


@app.get("/api/scenario/water-balance")
def scenario_water_balance(
    year: int = Query(default=2023),
    seed: str = Query(default="openwater-demo"),
) -> dict[str, Any]:
    """A what-if demand-versus-supply balance per marz, for the heatmap.

    Served from its own endpoint, not from /api/layers, because it is NOT
    data: the industrial component is invented and the municipal one is a
    national total apportioned by population. Keeping it off the layer list
    means it can never be mistaken for a measured series.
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


@app.post("/api/ask", response_model=AgentResponse)
async def ask(request: AskRequest) -> AgentResponse:
    store = get_store()
    agent = DeepSeekAgent(store)
    try:
        return await agent.ask(request.question, request.context)
    except AgentError as exc:
        # A configuration or routing failure is the user's to fix, so surface the
        # explanation rather than a stack trace.
        raise HTTPException(status_code=503, detail=str(exc)) from exc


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
