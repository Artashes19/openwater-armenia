"""HTTP surface, against the real committed seed data."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from openwater.main import app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def test_health_reports_loaded_data(client: TestClient):
    payload = client.get("/api/health").json()
    assert payload["status"] == "ok"
    assert payload["data"]["features"] > 100
    assert payload["data"]["observations"] > 0
    assert payload["data"]["permits"] == 79


def test_layers_are_listed(client: TestClient):
    layers = {layer["name"] for layer in client.get("/api/layers").json()["layers"]}
    assert layers == {
        "admin", "rivers", "lakes", "reservoirs", "stations", "reaches",
        "gauges", "groundwater", "utilities", "districts", "settlements",
        "permit_locations", "residential_permits",
    }


@pytest.mark.parametrize(
    "layer",
    [
        "admin", "rivers", "lakes", "reservoirs", "stations", "reaches",
        "gauges", "groundwater", "utilities", "districts", "settlements",
        "permit_locations", "residential_permits",
    ],
)
def test_layer_returns_valid_geojson(client: TestClient, layer: str):
    payload = client.get(f"/api/layers/{layer}").json()
    assert payload["type"] == "FeatureCollection"
    assert payload["features"]
    first = payload["features"][0]
    assert first["geometry"]["type"]
    assert first["properties"]["id"]
    assert first["properties"]["source_id"]


def test_unknown_layer_is_a_404(client: TestClient):
    assert client.get("/api/layers/pipelines").status_code == 404


def test_every_source_has_provenance_fields(client: TestClient):
    for source in client.get("/api/sources").json()["sources"]:
        assert source["url"]
        assert source["retrieved_at"]
        assert source["status"] in {"official", "secondary", "derived", "simulated"}
        assert source["organization"]


def test_observations_expose_missing_values_as_null(client: TestClient):
    stations = client.get("/api/layers/stations").json()["features"]
    station_id = stations[0]["properties"]["id"]
    payload = client.get(
        f"/api/features/{station_id}/observations", params={"metric": "discharge_m3s"}
    ).json()

    # Whatever the count, a missing value must be null and never 0.
    for record in payload["observations"]:
        assert record["value"] is None or isinstance(record["value"], (int, float))
    assert payload["missing_values"] == sum(
        1 for r in payload["observations"] if r["value"] is None
    )


def test_tool_endpoint_runs_without_a_model(client: TestClient):
    response = client.post(
        "/api/tools/features_in_region",
        json={
            "context": {
                "region": {
                    "type": "Polygon",
                    "coordinates": [[[44.0, 40.0], [44.8, 40.0], [44.8, 40.4],
                                     [44.0, 40.4], [44.0, 40.0]]],
                },
                "visible_layers": ["rivers", "stations"],
            },
            "arguments": {},
        },
    )
    payload = response.json()
    assert response.status_code == 200
    assert payload["count"] > 0
    assert set(payload["count_by_layer"]) <= {"rivers", "stations"}


def test_tool_endpoint_rejects_unknown_tools(client: TestClient):
    assert client.post("/api/tools/exec_sql", json={}).status_code == 400


def test_permit_endpoints_expose_licensed_text_only_records(client: TestClient):
    response = client.get("/api/permits", params={"active_on": "2026-08-08", "limit": 2})
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 79
    assert payload["returned_count"] == 2
    assert all(item["location_precision"] == "text_only" for item in payload["permits"])
    assert any("not actual" in note.lower() for note in payload["notes"])

    permit_id = payload["permits"][0]["id"]
    detail = client.get(f"/api/permits/{permit_id}").json()
    assert detail["permit"]["id"] == permit_id
    assert detail["source"]["id"] == "src-swcadastre-permits"


def test_permit_summary_and_validation_errors(client: TestClient):
    summary = client.get("/api/permits/summary", params={"group_by": "purpose"})
    assert summary.status_code == 200
    assert summary.json()["permit_row_count"] == 79
    assert summary.json()["distinct_permit_numbers"] == 67
    assert summary.json()["total_permitted_abstraction_m3_year"] > 0
    assert client.get("/api/permits", params={"active_on": "today"}).status_code == 400
    assert client.get("/api/permits/summary", params={"group_by": "geometry"}).status_code == 400


def test_permit_holder_candidates_are_explicitly_not_intakes(client: TestClient):
    payload = client.get("/api/layers/permit_locations").json()
    assert len(payload["features"]) == 12
    for feature in payload["features"]:
        assert feature["geometry"]["type"] == "Point"
        props = feature["properties"]
        assert props["kind"] == "permit_location"
        assert props["source_id"] == "src-osm-permit-holder-locations"
        assert "not a verified water intake" in props["represents"]
        assert "well" in props["warning"].lower()

    feature_id = payload["features"][0]["properties"]["id"]
    detail = client.get(f"/api/features/{feature_id}")
    assert detail.status_code == 200
    assert detail.json()["features"][0]["id"] == feature_id


def test_demo_payload_is_usable(client: TestClient):
    payload = client.get("/api/demo").json()
    assert payload["region"]["type"] == "Polygon"
    assert len(payload["questions"]) >= 5
    assert all(q["question"] for q in payload["questions"])
