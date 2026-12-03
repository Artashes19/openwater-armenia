"""Production integration tests for PostGIS, MVT vector tiles, deep per-entity
provenance, entity relations graph, 2020-2026 residential apartment demand &
cutoff-risk analysis, real Armstat water-loss analytics, gated exports,
official-only filtering, bilingual search, and /api/ask rate limiting.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from openwater.main import _ASK_BUCKETS, app
from openwater.datastore import get_store


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def test_postgis_backend_is_active_when_configured(client: TestClient):
    payload = client.get("/api/health").json()
    assert payload["status"] == "ok"
    assert payload["data"]["residential_developments"] >= 50
    assert payload["data"]["relations"] > 2000
    if payload["database"]["postgis_configured"]:
        assert payload["database"]["mode"] == "postgis"


def test_mvt_vector_tiles_served_from_postgis(client: TestClient):
    store = get_store()
    if store.backend_mode != "postgis":
        pytest.skip("PostGIS not active in this test environment")
    # Tile covering Armenia at z=7 (x=79, y=48)
    resp = client.get("/api/tiles/rivers/7/79/48.pbf")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/vnd.mapbox-vector-tile"
    assert len(resp.content) > 100

    # Tile covering Yerevan residential developments at z=10 (x=638, y=386)
    res_tile = client.get("/api/tiles/residential_permits/10/638/386.pbf")
    assert res_tile.status_code == 200
    assert len(res_tile.content) > 50


def test_official_only_filter_restricts_layers(client: TestClient):
    all_gw = client.get("/api/layers/groundwater").json()["features"]
    off_gw = client.get("/api/layers/groundwater", params={"official_only": "true"}).json()["features"]
    assert len(all_gw) > len(off_gw) > 0
    assert all(f["properties"]["status"] == "official" for f in off_gw)

    # Rivers are OSM secondary; official_only returns empty rather than mislabelling
    off_rivers = client.get("/api/layers/rivers", params={"official_only": "true"}).json()["features"]
    assert off_rivers == []


def test_deep_per_entity_source_urls_present(client: TestClient):
    detail = client.get("/api/features/lake:lake-sevan:36956").json()
    feat = detail["features"][0]
    assert feat["source_url"].startswith("https://www.openstreetmap.org/")
    assert feat["relation_count"] > 0

    defanse = client.get("/api/features/residential:defanse-housing").json()["features"][0]
    assert defanse["source_url"] == "https://defansehousing.com/"
    assert defanse["properties"]["planned_residents_est"] == 45000


def test_entity_relations_trace_kechut_to_sevan_to_hrazdan(client: TestClient):
    res = client.get(
        "/api/features/reservoir:kechut-reservoir:79289845/relations",
        params={"direction": "outgoing", "max_depth": 2},
    )
    assert res.status_code == 200
    payload = res.json()
    assert payload["edge_count"] > 0
    target_ids = set(payload["connected_feature_ids"])
    assert "lake:lake-sevan:36956" in target_ids
    assert "river:hrazdan" in target_ids
    assert any(e["relation_type"] == "transfers_to" for e in payload["edges"])


def test_residential_developments_includes_defanse_and_cutoff_risk(client: TestClient):
    res = client.get("/api/residential-developments")
    assert res.status_code == 200
    payload = res.json()
    assert payload["summary"]["development_count"] >= 50
    assert payload["summary"]["total_water_demand_norm_mcm_year"] > 4.0
    assert payload["by_district"][0]["district_name"] == "Ajapnyak"
    assert any(d["name_en"] == "Defanse Housing" for d in payload["developments"])
    assert any("norm-based" in c.lower() for c in payload["caveats"])


def test_water_losses_endpoint_reports_real_armstat_and_districts(client: TestClient):
    res = client.get("/api/water-losses", params={"year": 2023})
    assert res.status_code == 200
    payload = res.json()
    assert payload["national_summary"]["highest_loss_marz"] == "Lori"
    assert payload["national_summary"]["highest_loss_marz_pct"] == pytest.approx(65.05, abs=0.1)
    assert payload["national_summary"]["highest_abstraction_marz"] == "Ararat"
    assert payload["national_summary"]["highest_residential_demand_district"] == "Ajapnyak"
    assert len(payload["yerevan_districts"]) == 12


def test_bilingual_search_en_and_hy(client: TestClient):
    hy = client.get("/api/search", params={"q": "Դեֆանս"}).json()
    assert any(r["id"] == "residential:defanse-housing" for r in hy["results"])

    en = client.get("/api/search", params={"q": "Sevan"}).json()
    assert any(r["id"] == "lake:lake-sevan:36956" for r in en["results"])


def test_export_open_layer_and_block_non_redistributable(client: TestClient):
    csv_resp = client.get("/api/export/reservoirs", params={"format": "csv"})
    assert csv_resp.status_code == 200
    assert "source_url" in csv_resp.text
    assert "reservoir:" in csv_resp.text

    geo_resp = client.get("/api/export/residential_permits", params={"format": "geojson"})
    assert geo_resp.status_code == 200
    assert geo_resp.json()["metadata"]["sources"]

    # Yerevan Municipality GIS districts have no published reuse license -> view-only (403)
    blocked = client.get("/api/export/districts", params={"format": "geojson"})
    assert blocked.status_code == 403
    assert "view-only" in blocked.json()["detail"].lower()


def test_rate_limiter_enforces_per_ip_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from openwater import config
    _ASK_BUCKETS.clear()
    settings = config.get_settings()
    monkeypatch.setattr(settings, "ask_rate_limit_per_min", 1)

    # First call consumes the 1/min slot (even if agent returns fast mock/error)
    from openwater.agent import DeepSeekAgent, AgentResponse
    async def fake_ask(self, q, ctx):  # noqa: ANN001, ARG001
        return AgentResponse(answer="ok", limitations=["test"])
    monkeypatch.setattr(DeepSeekAgent, "ask", fake_ask)

    first = client.post("/api/ask", json={"question": "hi"})
    assert first.status_code == 200
    second = client.post("/api/ask", json={"question": "hi again"})
    assert second.status_code == 429
    _ASK_BUCKETS.clear()


def test_grounding_extracts_facts_for_all_production_tools(seed_store):
    from openwater.grounding import extract_claimable_facts
    from openwater.tools.relations import trace_entity_relations
    from openwater.tools.urban_water import (
        analyze_residential_water_pressure,
        analyze_water_losses_and_stress,
    )

    rel_res = trace_entity_relations(seed_store, entity_id="residential:defanse-housing", direction="both", max_depth=2)
    rel_facts = extract_claimable_facts("op-rel", "trace_entity_relations", rel_res)
    assert any(f.metric == "relation_edge_count" for f in rel_facts)

    res_pressure = analyze_residential_water_pressure(seed_store, district_query="Ajapnyak")
    res_facts = extract_claimable_facts("op-res", "analyze_residential_water_pressure", res_pressure)
    assert any(f.metric == "water_demand_norm_m3_year" and f.entity_id == "residential:defanse-housing" for f in res_facts)

    loss_res = analyze_water_losses_and_stress(seed_store, year=2023)
    loss_facts = extract_claimable_facts("op-loss", "analyze_water_losses_and_stress", loss_res)
    assert any(f.metric == "water_transit_loss_pct" for f in loss_facts)

