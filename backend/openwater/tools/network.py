"""River-network connectivity.

This is the one tool that can say something proximity cannot. Two features
being 2 km apart implies nothing — they may sit in different catchments on
opposite sides of a ridge. Two features on a connected flow path have a real
hydrological relationship, and water at the upstream one reaches the
downstream one.

Connectivity comes from HydroRIVERS' NEXT_DOWN links, walked deterministically.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Sequence

from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from ..datastore import DataStore

DEFAULT_MAX_REACHES = 150
MAX_REACHES = 600
# How far from the flow path a feature can sit and still be reported as "on" it.
CORRIDOR_M = 1000.0


def _filter_by_flow_direction(
    store: DataStore,
    reach_ids: list[str],
    polygon: BaseGeometry,
    direction: str,
) -> list[str]:
    """Keep only the reaches flowing the way the trace is going.

    A lake is touched by its inflows AND its outlet. Seeding an upstream trace
    from the outlet puts it in the lake's own "what drains into me" answer —
    the Hrazdan, which flows OUT of Sevan, appeared in Sevan's upstream set.

    HydroRIVERS digitises each reach in the direction of flow, so the last
    vertex is the downstream end (verified against NEXT_DOWN across the whole
    Armenian network). A reach whose downstream end is inside the polygon flows
    in; one whose downstream end is outside flows out.
    """
    inflows, outflows = [], []
    for reach_id in reach_ids:
        geom = store.metric_geometry(reach_id)
        if geom is None or geom.is_empty:
            continue
        coords = _last_coordinate(geom)
        if coords is None:
            continue
        (inflows if polygon.contains(Point(coords)) else outflows).append(reach_id)

    return inflows if direction == "upstream" else outflows


def _last_coordinate(geom: BaseGeometry) -> tuple[float, float] | None:
    if geom.geom_type == "LineString":
        return geom.coords[-1]
    if geom.geom_type == "MultiLineString" and not geom.is_empty:
        return list(geom.geoms)[-1].coords[-1]
    return None


def _starting_reaches(
    store: DataStore, feature_id: str, direction: str = "upstream"
) -> tuple[list[str], list[str], str]:
    """Resolve a feature to (walk seeds, all touching reaches, problem).

    A point sits on one reach. A polygon — a lake, reservoir or administrative
    area — is entered and left by many, so seeding from only the nearest one
    would trace a single tributary and badly understate the catchment.

    The two lists differ on purpose. The seeds are direction-filtered so an
    upstream trace does not walk out through the outlet. The full touching set
    is kept because the catchment question ("how large an area drains here?")
    is answered by the outlet, which the seeds deliberately exclude.
    """
    feature = store.feature(feature_id)
    if feature is None:
        return [], [], f"Unknown feature '{feature_id}'."
    if feature.layer == "reaches":
        return [feature_id], [feature_id], ""

    origin = store.metric_geometry(feature_id)
    if origin is None:
        return [], [], f"Feature '{feature_id}' has no geometry."

    reaches = store.by_layer.get("reaches", [])
    if not reaches:
        return [], [], "No river network is loaded, so connectivity cannot be computed."

    if origin.geom_type in {"Polygon", "MultiPolygon"}:
        touching = [
            reach.id for reach in reaches
            if (geom := store.metric_geometry(reach.id)) is not None and origin.intersects(geom)
        ]
        if touching:
            directed = _filter_by_flow_direction(store, touching, origin, direction)
            # If every touching reach points the same way, keep them all rather
            # than returning nothing.
            return (directed or touching), touching, ""
        # Fall through to nearest-reach for a polygon the network misses.

    best_id, best_distance = None, float("inf")
    for reach in reaches:
        geom = store.metric_geometry(reach.id)
        if geom is None:
            continue
        distance = origin.distance(geom)
        if distance < best_distance:
            best_distance, best_id = distance, reach.id

    if best_id is None or best_distance > 5000:
        return [], [], (
            f"'{feature.name}' is {best_distance/1000:.1f} km from the nearest mapped "
            "reach, too far to place it on the river network."
        )
    return [best_id], [best_id], ""


def trace_network(
    store: DataStore,
    feature_id: str,
    direction: str = "upstream",
    max_reaches: int = DEFAULT_MAX_REACHES,
    include_layers: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Walk the flow network from a feature, upstream or downstream."""
    max_reaches = max(1, min(int(max_reaches), MAX_REACHES))
    direction = direction if direction in {"upstream", "downstream"} else "upstream"

    start_ids, touching_ids, problem = _starting_reaches(store, feature_id, direction)
    if not start_ids:
        return {
            "operation": "trace_network",
            "direction": direction,
            "count": 0,
            "reaches": [],
            "connected_features": [],
            "source_ids": [],
            "notes": [problem],
        }

    visited: list[str] = []
    seen = set(start_ids)
    queue = deque(start_ids)
    truncated = False

    while queue:
        current = queue.popleft()
        visited.append(current)
        if len(visited) >= max_reaches:
            truncated = bool(queue) or (
                current in store.next_down if direction == "downstream"
                else bool(store.upstream_of.get(current))
            )
            break
        if direction == "downstream":
            nxt = store.next_down.get(current)
            neighbours = [nxt] if nxt else []
        else:
            neighbours = store.upstream_of.get(current, [])
        for neighbour in neighbours:
            if neighbour not in seen:
                seen.add(neighbour)
                queue.append(neighbour)

    reaches = []
    total_length = 0.0
    for reach_id in visited:
        feature = store.feature(reach_id)
        if feature is None:
            continue
        props = feature.properties
        total_length += float(props.get("length_km") or 0.0)
        reaches.append({
            "id": reach_id,
            "discharge_avg_m3s": props.get("discharge_avg_m3s"),
            "catchment_km2": props.get("catchment_km2"),
            "stream_order": props.get("stream_order"),
            "length_km": props.get("length_km"),
            "source_id": feature.source_id,
        })

    connected = _features_along(store, visited, include_layers, exclude={feature_id})

    source_ids = {r["source_id"] for r in reaches}
    source_ids |= {f["source_id"] for f in connected}

    notes = [
        "Connectivity follows the mapped river network, so these features share a "
        "flow path with the starting feature — unlike a distance search, which does not "
        "imply any hydrological relationship.",
        "The network is modelled at about 500 m resolution; very small channels, "
        "canals and pipes are not represented.",
    ]
    if direction == "downstream":
        notes.append(
            "Being downstream means water passing the starting feature can reach these. "
            "It does not by itself establish that anything actually does."
        )
    if truncated:
        notes.append(f"Walk stopped at the {max_reaches}-reach limit; there is more network beyond.")

    # Catchment comes from every touching reach, not just the walk seeds. The
    # outlet holds the total drained area and is excluded from an upstream
    # walk, so using seeds alone would understate a lake's catchment. Take the
    # largest rather than the sum, which would double-count nested basins.
    catchment_features = [store.feature(rid) for rid in touching_ids]
    catchments = [
        f.properties.get("catchment_km2") for f in catchment_features
        if f is not None and f.properties.get("catchment_km2") is not None
    ]
    discharges = [
        f.properties.get("discharge_avg_m3s") for f in catchment_features
        if f is not None and f.properties.get("discharge_avg_m3s") is not None
    ]

    return {
        "operation": "trace_network",
        "direction": direction,
        "start_feature_id": feature_id,
        "start_reach_ids": start_ids,
        # For an upstream trace this is the real drained area above the point.
        "start_catchment_km2": max(catchments) if catchments else None,
        "start_discharge_avg_m3s": max(discharges) if discharges else None,
        "network_resolution_m": 500,
        "count": len(reaches),
        "total_length_km": round(total_length, 2),
        "reaches": reaches,
        "connected_features": connected,
        "connected_count_by_layer": _count_by_layer(connected),
        "source_ids": sorted(source_ids),
        "truncated": truncated,
        "notes": notes,
    }


def _features_along(
    store: DataStore,
    reach_ids: Sequence[str],
    include_layers: Sequence[str] | None,
    exclude: set[str],
) -> list[dict[str, Any]]:
    """Features from other layers sitting on the traced flow path."""
    layers = set(include_layers or ["stations", "reservoirs", "lakes"])
    layers.discard("reaches")
    if not layers or not reach_ids:
        return []

    geoms: list[BaseGeometry] = [
        store.metric_geometry(rid) for rid in reach_ids if store.metric_geometry(rid) is not None
    ]
    if not geoms:
        return []
    corridor = unary_union(geoms).buffer(CORRIDOR_M)

    found: list[dict[str, Any]] = []
    for feature in store.layer_features(layers):
        if feature.id in exclude:
            continue
        geom = store.metric_geometry(feature.id)
        if geom is None or not corridor.intersects(geom):
            continue
        found.append({
            "id": feature.id,
            "name": feature.name,
            "kind": feature.kind,
            "layer": feature.layer,
            "source_id": feature.source_id,
        })
    found.sort(key=lambda f: (f["layer"], f["name"]))
    return found


def _count_by_layer(features: Sequence[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for feature in features:
        counts[feature["layer"]] = counts.get(feature["layer"], 0) + 1
    return counts
