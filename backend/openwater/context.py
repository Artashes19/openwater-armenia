"""Map context: what the user is currently looking at, as structured data.

The agent never sees a screenshot. It sees this.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from shapely.geometry import box, shape
from shapely.geometry.base import BaseGeometry

from .config import ARMENIA_BBOX

RegionOrigin = Literal["drawn", "selected_feature", "viewport", "country"]


class Viewport(BaseModel):
    west: float
    south: float
    east: float
    north: float

    def to_geometry(self) -> BaseGeometry:
        return box(self.west, self.south, self.east, self.north)


class TimeRange(BaseModel):
    start: str | None = None
    end: str | None = None


class MapContext(BaseModel):
    """Everything the frontend knows about the current map state."""

    region: dict[str, Any] | None = None  # GeoJSON geometry drawn by the user
    selected_feature_ids: list[str] = Field(default_factory=list)
    viewport: Viewport | None = None
    visible_layers: list[str] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)
    time_range: TimeRange | None = None


class ResolvedRegion(BaseModel):
    """The region the analysis actually ran on, plus how it was chosen."""

    origin: RegionOrigin
    label: str
    geometry: dict[str, Any]

    def to_shape(self) -> BaseGeometry:
        return shape(self.geometry)


def resolve_region(context: MapContext, store: Any) -> ResolvedRegion:
    """Pick the analysis region using the documented priority order.

    drawn region > selected feature > current viewport > all of Armenia.
    """
    if context.region:
        return ResolvedRegion(
            origin="drawn",
            label="the region you drew on the map",
            geometry=context.region,
        )

    if context.selected_feature_ids:
        geoms = [
            store.geometry(fid)
            for fid in context.selected_feature_ids
            if store.geometry(fid) is not None
        ]
        if geoms:
            merged = geoms[0]
            for geom in geoms[1:]:
                merged = merged.union(geom)
            names = [
                store.feature(fid).name
                for fid in context.selected_feature_ids
                if store.feature(fid) is not None
            ]
            return ResolvedRegion(
                origin="selected_feature",
                label="the selected feature(s): " + ", ".join(names),
                geometry=merged.__geo_interface__,
            )

    if context.viewport:
        return ResolvedRegion(
            origin="viewport",
            label="the current map view",
            geometry=context.viewport.to_geometry().__geo_interface__,
        )

    west, south, east, north = ARMENIA_BBOX
    return ResolvedRegion(
        origin="country",
        label="all of Armenia (no region selected)",
        geometry=box(west, south, east, north).__geo_interface__,
    )
