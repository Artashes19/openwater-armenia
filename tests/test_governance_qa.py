"""Senior QA & Product Owner test suite covering expanded 2020-2026 sources
(including Bedeck Shengavit & 55+ complexes), Armstat 2024-2025 balance,
Government Water Ledger, Pre-Permit Impact Simulator, Regulatory Dossiers,
and PostGIS data integrity.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from openwater.grounding import extract_claimable_facts
from openwater.main import app
from openwater.tools.governance import (
    build_entity_dossier,
    build_water_ledger,
    simulate_new_permit_impact,
)


def test_expanded_residential_sources_completeness_and_provenance(seed_store):
    devs = seed_store.residential_developments
    assert len(devs) >= 50, f"Expected >=50 developments, got {len(devs)}"

    required_slugs = {
        "residential:bedeck-shengavit",
        "residential:bedeck-davtashen",
        "residential:bedeck-nor-nork-davit-bek",
        "residential:bedeck-erebuni",
        "residential:bedeck-abovyan",
        "residential:defanse-housing",
        "residential:millennium-park",
        "residential:new-shengavit-sahakyanshin",
        "residential:skyline-evn-renshin",
        "residential:artlife-kempinski-residences",
        "residential:almast-residence-elite",
        "residential:amanoo-nork-marash",
    }
    present_entity_ids = {d.entity_id for d in devs.values()}
    assert required_slugs.issubset(present_entity_ids)

    # Strict provenance audit across every single development
    for dev in devs.values():
        assert dev.source_url and dev.source_url.startswith("https://"), f"Missing HTTPS source_url on {dev.id}"
        assert dev.status != "simulated"
        assert dev.water_demand_norm_m3_year and dev.water_demand_norm_m3_year > 0
        assert "not metered" in dev.demand_basis.lower()
        feat = seed_store.feature(dev.entity_id)
        assert feat is not None
        assert feat.document_ref, f"Missing document_ref on {dev.entity_id}"

    # Verify Bedeck Shengavit specifics
    bedeck = next(d for d in devs.values() if d.entity_id == "residential:bedeck-shengavit")
    assert bedeck.district_name == "Shengavit"
    assert bedeck.district_id == "district:yerevan:01-011"
    assert "bedeck.am" in bedeck.source_url
    assert "Frunze" in bedeck.address


def test_armstat_2024_2025_national_balance_and_trunk_relations(seed_store):
    armenia_id = "admin:adm0:the-republic-of-armenia"
    obs = seed_store.observations_for([armenia_id], "water_abstraction_mcm")
    by_year = {str(r.timestamp)[:4]: float(r.value) for r in obs.itertuples(index=False) if r.value == r.value}
    assert by_year.get("2024") == pytest.approx(3314.0, abs=0.5)
    assert by_year.get("2025") == pytest.approx(3743.3, abs=0.5)

    # Check Veolia trunk supply & Sevan-Hrazdan irrigation relations exist
    rel_types = {r.relation_type for r in seed_store.relations}
    assert "supplies_drinking_water" in rel_types
    assert "irrigates" in rel_types
    assert len(seed_store.relations) >= 3200


def test_water_ledger_and_recoverable_monotonicity(seed_store):
    l15 = build_water_ledger(seed_store, year=2023, target_loss_pct=15.0)
    l35 = build_water_ledger(seed_store, year=2023, target_loss_pct=35.0)
    assert l15["national_summary"]["total_recoverable_at_target_mcm"] > l35["national_summary"]["total_recoverable_at_target_mcm"]
    assert l15["sevan_compliance"]["legal_compliance_gap_m"] < 0
    assert l15["national_summary"]["total_mapped_developments"] >= 50
    assert l15["greater_yerevan_kotayk_ring"]["developments_count"] >= 5

    shengavit = next(d for d in l15["yerevan_districts"] if d["name_en"] == "Shengavit")
    assert shengavit["residential_developments_count"] >= 4
    assert any("Azat" in s["name"] for s in shengavit["primary_supply_sources"])


def test_permit_impact_simulator_and_grounding(seed_store):
    res = simulate_new_permit_impact(seed_store, district="Shengavit", apartments=400, commercial_factor=1.1)
    assert "error" not in res
    assert res["district"]["name_en"] == "Shengavit"
    assert res["proposed_project"]["apartments"] == 400
    assert res["proposed_project"]["peak_hour_demand_l_s"] > res["proposed_project"]["water_demand_norm_l_s"]
    assert res["advisory"]["level"] in {"high_stress_upgrade_required", "elevated_review_required"}

    facts = extract_claimable_facts("op-sim", "simulate_new_permit_impact", res)
    assert any(f.metric == "water_demand_norm_m3_year" for f in facts)
    assert any(f.metric == "peak_hour_demand_l_s" for f in facts)

    # Validation edge cases
    assert "error" in simulate_new_permit_impact(seed_store, district="Shengavit", apartments=0)
    assert "error" in simulate_new_permit_impact(seed_store, district="Shengavit", apartments=-5)
    assert "error" in simulate_new_permit_impact(seed_store, district="Atlantis", apartments=100)


def test_regulatory_dossier_and_governance_http_endpoints():
    client = TestClient(app)

    # Bilingual search finds Bedeck Shengavit in EN and HY
    for query in ("Bedeck Shengavit", "Բիդեք Շենգավիթ"):
        r = client.get(f"/api/search?q={query}")
        assert r.status_code == 200
        hits = r.json()["results"]
        assert any(h["id"] == "residential:bedeck-shengavit" for h in hits), f"Failed search for {query}"

    # Water ledger JSON & CSV
    r_json = client.get("/api/water-ledger?year=2023&target_loss_pct=25")
    assert r_json.status_code == 200
    assert r_json.json()["national_summary"]["total_mapped_developments"] >= 50

    r_csv = client.get("/api/water-ledger?year=2023&target_loss_pct=25&format=csv")
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers["content-type"]
    assert "Shengavit" in r_csv.text and "Lori" in r_csv.text

    # Permit simulator HTTP endpoint + error validation
    r_sim = client.post("/api/simulate/permit-impact", json={"district": "Ajapnyak", "apartments": 500})
    assert r_sim.status_code == 200
    assert r_sim.json()["advisory"]["level"] == "high_stress_upgrade_required"

    r_bad = client.post("/api/simulate/permit-impact", json={"district": "Ajapnyak", "apartments": 0})
    assert r_bad.status_code == 400

    # Dossier endpoint
    r_dos = client.get("/api/features/residential%3Abedeck-shengavit/dossier")
    assert r_dos.status_code == 200
    dos = r_dos.json()
    assert dos["entity"]["source_url"] == "https://bedeck.am/"
    assert dos["relations_summary"]["edge_count"] >= 1

    r_sevan = client.get("/api/features/lake%3Alake-sevan%3A36956/dossier?official_only=true")
    assert r_sevan.status_code == 200
    assert all(m["status"] == "official" for m in r_sevan.json()["latest_observations"])

    assert client.get("/api/features/nonexistent-id-xyz/dossier").status_code == 404
