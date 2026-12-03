"""Core domain models: Source, Feature, Observation, Metric, Permit,
ResidentialDevelopment, and EntityRelation.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

# Provenance status, applied to sources and records. Record type still matters:
# an official permit is authoritative as a licence, but is not a measurement.
SourceStatus = Literal["official", "secondary", "derived", "simulated"]

TrustTier = Literal[
    "official",
    "secondary_measured",
    "secondary_modelled",
    "secondary_geometry",
    "derived",
]

FeatureKind = Literal[
    "admin",
    "river",
    "lake",
    "reservoir",
    "station",
    "reach",
    # Real meteorological stations (NOAA GHCN), as opposed to the derived
    # "station" points. Kept a separate kind so the two can never be conflated.
    "gauge",
    # Groundwater zones and named aquifers.
    "groundwater",
    # Built water infrastructure: mains, sewers, storm drains, fountains.
    "utility",
    # Sub-marz administrative units (Yerevan's 12 districts).
    "district",
    # Inhabited places: cities, towns, villages, hamlets.
    "settlement",
    # Named permit-holder/facility candidate; never a verified intake point.
    "permit_location",
    # Recent (2020-2026) residential apartment construction developments.
    "residential_permit",
]

# Layer names shared with the frontend. One layer per toggleable map layer.
LayerName = Literal[
    "admin",
    "rivers",
    "lakes",
    "reservoirs",
    "stations",
    "reaches",
    "gauges",
    "groundwater",
    "utilities",
    "districts",
    "settlements",
    "permit_locations",
    "residential_permits",
]

LinkMethod = Literal[
    "official_explicit",
    "topological",
    "spatial_contained",
    "spatial_proximity",
    "text_matched",
]

CutoffRiskLevel = Literal["high", "elevated", "moderate", "low"]


class Source(BaseModel):
    """Where a feature, observation, permit, or relation came from."""

    id: str
    name: str
    organization: str
    url: str
    retrieved_at: date
    status: SourceStatus
    trust_tier: TrustTier = "secondary_geometry"
    license: str | None = None
    redistributable: bool = True
    notes: str | None = None


class Feature(BaseModel):
    """A river, lake, reservoir, station, administrative area, or development."""

    id: str
    kind: FeatureKind
    layer: LayerName
    name: str
    name_hy: str | None = None
    geometry: dict[str, Any]  # GeoJSON geometry, WGS84
    properties: dict[str, Any] = Field(default_factory=dict)
    source_id: str
    status: SourceStatus = "secondary"
    trust_tier: TrustTier = "secondary_geometry"
    upstream_id: str | None = None
    source_url: str | None = None
    document_ref: str | None = None
    retrieved_at: date | None = None

    def to_geojson(self) -> dict[str, Any]:
        return {
            "type": "Feature",
            "id": self.id,
            "geometry": self.geometry,
            "properties": {
                "id": self.id,
                "kind": self.kind,
                "layer": self.layer,
                "name": self.name,
                "name_hy": self.name_hy,
                "source_id": self.source_id,
                "status": self.status,
                "trust_tier": self.trust_tier,
                "upstream_id": self.upstream_id,
                "source_url": self.source_url,
                "document_ref": self.document_ref,
                "retrieved_at": self.retrieved_at.isoformat() if self.retrieved_at else None,
                **self.properties,
            },
        }


class Observation(BaseModel):
    """One measurement of one metric for one feature at one time."""

    id: str
    feature_id: str
    metric: str
    timestamp: date
    value: float | None  # None means "not measured" — never coerce to zero
    unit: str
    source_id: str
    status: SourceStatus
    trust_tier: TrustTier = "secondary_modelled"
    source_url: str | None = None
    document_ref: str | None = None


class Metric(BaseModel):
    """Description of an available metric, for the agent and the UI."""

    key: str
    label: str
    label_hy: str | None = None
    unit: str
    description: str
    higher_is_better: bool | None = None
    measurement_method: str | None = None


class Permit(BaseModel):
    """One row from the official water-use permit register.

    A permit records licensed quantities, not observed withdrawal or
    consumption. Locations remain text-only until a separate geocoding stage
    can assign defensible geometry and precision metadata.
    """

    id: str
    permit_number: str
    holder_name: str
    permit_type: str
    valid_from: date | None = None
    valid_to: date | None = None
    basin: str
    intake_resource_name: str
    intake_resource_type: str
    intake_location: str
    use_location: str | None = None
    purpose: str
    permitted_abstraction_m3_year: float | None = None
    permitted_abstraction_l_s: float | None = None
    discharge_resource_name: str | None = None
    permitted_discharge_m3_year: float | None = None
    permitted_discharge_l_s: float | None = None
    location_precision: Literal["text_only", "settlement_centroid", "district_centroid", "exact"]
    source_id: str
    status: SourceStatus
    source_url: str | None = None
    retrieved_at: date


class ResidentialDevelopment(BaseModel):
    """A major multi-apartment residential complex permitted in 2020-2026.

    Water demand fields are norm-based engineering estimates (SNiP 2.04.02-84 /
    Armstat per-capita domestic norms), never metered consumption.
    """

    id: str
    entity_id: str
    name_en: str
    name_hy: str | None = None
    developer: str | None = None
    district_id: str | None = None
    district_name: str
    address: str
    permit_year: int
    permit_authority: str
    buildings_count: int | None = None
    apartments_est: int | None = None
    planned_residents_est: int | None = None
    area_ha: float | None = None
    water_demand_norm_m3_year: float | None = None
    water_demand_norm_l_s: float | None = None
    demand_basis: str
    cutoff_risk_level: CutoffRiskLevel
    cutoff_notes: str | None = None
    source_id: str
    source_url: str
    status: SourceStatus
    retrieved_at: date


class EntityRelation(BaseModel):
    """Directed, typed, provenance-backed edge between two geographic entities."""

    id: str
    from_entity_id: str
    to_entity_id: str
    relation_type: str
    link_method: LinkMethod
    confidence: float = 1.0
    quantity: float | None = None
    share_pct: float | None = None
    unit: str | None = None
    period: str | None = None
    notes: str | None = None
    source_id: str
    source_url: str | None = None
