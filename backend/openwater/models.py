"""The three core concepts: Feature, Observation, Source.

Deliberately small. Spatial relationships are computed on demand rather than
modelled up front, so there is no relationship table and no ontology here.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

# Provenance status, applied to sources and records. Record type still matters:
# an official permit is authoritative as a licence, but is not a measurement.
SourceStatus = Literal["official", "secondary", "derived", "simulated"]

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
]

# Layer names shared with the frontend. One layer per toggleable map layer.
# "rivers" is OSM display geometry; "reaches" is the HydroRIVERS hydrological
# network that carries discharge, catchment and upstream/downstream topology.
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
]


class Source(BaseModel):
    """Where a feature or observation came from."""

    id: str
    name: str
    organization: str
    url: str
    retrieved_at: date
    status: SourceStatus
    license: str | None = None
    notes: str | None = None


class Feature(BaseModel):
    """A river, lake, reservoir, station or administrative area."""

    id: str
    kind: FeatureKind
    layer: LayerName
    name: str
    name_hy: str | None = None
    geometry: dict[str, Any]  # GeoJSON geometry, WGS84
    properties: dict[str, Any] = Field(default_factory=dict)
    source_id: str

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


class Metric(BaseModel):
    """Description of an available metric, for the agent and the UI."""

    key: str
    label: str
    unit: str
    description: str
    higher_is_better: bool | None = None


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
    retrieved_at: date
