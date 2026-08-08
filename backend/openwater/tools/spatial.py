"""Deterministic spatial analysis.

The agent chooses which of these to call; it never estimates a spatial
relationship itself. Every returned record carries its feature id and source id
so an answer can be traced back to provenance.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from ..datastore import DataStore, to_metric

# Guard rails so a runaway query cannot flood the agent's context window.
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


def _feature_record(store: DataStore, feature_id: str, **extra: Any) -> dict[str, Any]:
    feature = store.feature(feature_id)
    if feature is None:
        return {"id": feature_id, "error": "unknown feature"}
    record = {
        "id": feature.id,
        "name": feature.name,
        "name_hy": feature.name_hy,
        "kind": feature.kind,
        "layer": feature.layer,
        "source_id": feature.source_id,
    }
    record.update(extra)
    return record


def _measure(geom: BaseGeometry) -> dict[str, float]:
    """Length in km for lines, area in km2 for polygons, measured in metric CRS."""
    metric = to_metric(geom)
    out: dict[str, float] = {}
    if geom.geom_type in {"LineString", "MultiLineString"}:
        out["length_km"] = round(metric.length / 1000.0, 3)
    elif geom.geom_type in {"Polygon", "MultiPolygon"}:
        out["area_km2"] = round(metric.area / 1_000_000.0, 4)
    return out


def features_in_region(
    store: DataStore,
    region: dict[str, Any],
    layers: Sequence[str] | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Features whose geometry intersects the region.

    For lines the length inside the region is reported; for polygons the area
    inside the region. Both are clipped to the region, not the whole feature.
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    region_geom = shape(region)
    if not region_geom.is_valid:
        region_geom = region_geom.buffer(0)

    wanted = set(layers) if layers else None
    results: list[dict[str, Any]] = []
    truncated = False

    for feature_id in store.candidate_ids(region_geom):
        feature = store.feature(feature_id)
        if feature is None:
            continue
        if wanted is not None and feature.layer not in wanted:
            continue
        geom = store.geometry(feature_id)
        if geom is None or not region_geom.intersects(geom):
            continue

        clipped = region_geom.intersection(geom)
        record = _feature_record(
            store,
            feature_id,
            fully_inside=region_geom.contains(geom),
            **{f"{k}_in_region": v for k, v in _measure(clipped).items()},
        )
        results.append(record)
        if len(results) >= limit:
            truncated = True
            break

    results.sort(key=lambda r: (r.get("layer", ""), r.get("name", "")))
    by_layer: dict[str, int] = {}
    for record in results:
        by_layer[record.get("layer", "unknown")] = by_layer.get(record.get("layer", "unknown"), 0) + 1

    notes: list[str] = []
    if truncated:
        notes.append(f"Result truncated at the {limit}-feature limit; counts are a lower bound.")
    if wanted is not None:
        notes.append(f"Restricted to layers: {', '.join(sorted(wanted))}.")

    return {
        "operation": "features_in_region",
        "count": len(results),
        "count_by_layer": by_layer,
        "features": results,
        "source_ids": sorted({r["source_id"] for r in results if "source_id" in r}),
        "truncated": truncated,
        "notes": notes,
    }


def nearby_features(
    store: DataStore,
    target_layers: Sequence[str],
    radius_m: float,
    near_feature_ids: Sequence[str] | None = None,
    near_layers: Sequence[str] | None = None,
    region: dict[str, Any] | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Target-layer features within ``radius_m`` of a reference set.

    The reference set is either explicit feature ids or every feature in
    ``near_layers``. Distances are straight-line, measured between the closest
    points of the two geometries in the metric CRS.
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    radius_m = float(radius_m)

    region_geom: BaseGeometry | None = None
    if region:
        region_geom = shape(region)
        if not region_geom.is_valid:
            region_geom = region_geom.buffer(0)

    reference_ids = _resolve_reference_ids(store, near_feature_ids, near_layers)
    if not reference_ids:
        return {
            "operation": "nearby_features",
            "count": 0,
            "matches": [],
            "source_ids": [],
            "reference_count": 0,
            "notes": ["No reference features found, so no proximity test could be run."],
        }

    candidates = _candidate_targets(store, target_layers, region_geom)
    reference_geoms = {
        fid: store.metric_geometry(fid)
        for fid in reference_ids
        if store.metric_geometry(fid) is not None
    }

    matches: list[dict[str, Any]] = []
    truncated = False
    for feature_id in candidates:
        target_geom = store.metric_geometry(feature_id)
        if target_geom is None:
            continue
        best_id: str | None = None
        best_distance = float("inf")
        for ref_id, ref_geom in reference_geoms.items():
            if ref_id == feature_id:
                continue
            distance = target_geom.distance(ref_geom)
            if distance < best_distance:
                best_distance = distance
                best_id = ref_id
        if best_id is None or best_distance > radius_m:
            continue
        matches.append(
            _feature_record(
                store,
                feature_id,
                nearest_feature_id=best_id,
                nearest_feature_name=store.feature(best_id).name,
                nearest_feature_source_id=store.feature(best_id).source_id,
                distance_m=round(best_distance, 1),
            )
        )
        if len(matches) >= limit:
            truncated = True
            break

    matches.sort(key=lambda r: r["distance_m"])
    source_ids = {r["source_id"] for r in matches if "source_id" in r}
    source_ids |= {r["nearest_feature_source_id"] for r in matches if "nearest_feature_source_id" in r}

    notes = [
        "Distances are straight-line between closest points, not along-channel "
        "or travel distance.",
        "Proximity does not establish influence, responsibility or causation.",
        "Reference features were searched country-wide, so a match may pair with a "
        "reference feature lying outside the region.",
    ]
    if truncated:
        notes.append(f"Result truncated at the {limit}-match limit.")

    return {
        "operation": "nearby_features",
        "count": len(matches),
        "reference_count": len(reference_geoms),
        "radius_m": radius_m,
        "matches": matches,
        "source_ids": sorted(source_ids),
        "truncated": truncated,
        "notes": notes,
    }


def _resolve_reference_ids(
    store: DataStore,
    near_feature_ids: Sequence[str] | None,
    near_layers: Sequence[str] | None,
) -> list[str]:
    if near_feature_ids:
        return [fid for fid in near_feature_ids if store.feature(fid) is not None]
    if near_layers:
        # Deliberately country-wide, not clipped to the region: the *targets* must
        # be in the region, but a reference feature just outside its edge still
        # makes a target "nearby". Clipping here would create false negatives at
        # the boundary.
        return [f.id for f in store.layer_features(near_layers)]
    return []


def _candidate_targets(
    store: DataStore,
    target_layers: Sequence[str],
    region_geom: BaseGeometry | None,
) -> list[str]:
    features = store.layer_features(target_layers)
    if region_geom is None:
        return [f.id for f in features]
    wanted = {f.id for f in features}
    return [
        fid
        for fid in store.candidate_ids(region_geom)
        if fid in wanted and region_geom.intersects(store.geometry(fid))
    ]


def feature_details(store: DataStore, feature_ids: Iterable[str]) -> dict[str, Any]:
    """Full attributes, geometry summary and source metadata for features."""
    details: list[dict[str, Any]] = []
    missing: list[str] = []
    sources: dict[str, Any] = {}

    for feature_id in feature_ids:
        feature = store.feature(feature_id)
        if feature is None:
            missing.append(feature_id)
            continue
        geom = store.geometry(feature_id)
        record = _feature_record(store, feature_id, **(_measure(geom) if geom else {}))
        record["properties"] = feature.properties
        if geom is not None:
            record["centroid"] = [round(geom.centroid.x, 6), round(geom.centroid.y, 6)]
            record["bbox"] = [round(v, 6) for v in geom.bounds]

        observed = store.observations_for([feature_id])
        record["available_metrics"] = sorted(observed["metric"].unique().tolist()) if not observed.empty else []
        record["observation_count"] = int(len(observed))

        source = store.source(feature.source_id)
        if source is not None:
            sources[source.id] = source.model_dump(mode="json")
        details.append(record)

    notes: list[str] = []
    if missing:
        notes.append(f"Unknown feature ids (not available): {', '.join(missing)}.")

    return {
        "operation": "feature_details",
        "count": len(details),
        "features": details,
        "sources": sources,
        "source_ids": sorted(sources),
        "missing_ids": missing,
        "notes": notes,
    }
