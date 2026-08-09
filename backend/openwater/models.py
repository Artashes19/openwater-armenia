"""The three core concepts: Feature, Observation, Source.

Deliberately small. Spatial relationships are computed on demand rather than
modelled up front, so there is no relationship table and no ontology here.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

# Provenance status, applied to both sources and individual observations so a
# simulated value can never be silently presented as an official measurement.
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
