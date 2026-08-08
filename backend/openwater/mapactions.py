"""Validation and materialisation of the map actions an agent requests.

The agent may only name things that already exist. Result-layer geometry is
assembled here from the datastore, so a model can never draw shapes onto the
map that are not backed by real features.
"""
from __future__ import annotations

from typing import Any

from .datastore import DataStore
from .tools.registry import LAYER_ENUM

VALID_ACTIONS = {
    "highlight_features",
    "fit_bounds",
    "set_layer_visibility",
    "add_result_layer",
    "open_feature",
    "open_chart",
}

MAX_ACTIONS = 8
MAX_FEATURES_PER_ACTION = 300


def validate_actions(
    raw_actions: list[dict[str, Any]] | None,
    store: DataStore,
    region_bbox: list[float] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (safe actions, warnings about anything dropped).

    ``region_bbox`` is the extent of the analysis region, used as the fallback
    target for a fit_bounds the model sent without any feature ids.
    """
    actions: list[dict[str, Any]] = []
    warnings: list[str] = []

    for raw in (raw_actions or [])[:MAX_ACTIONS]:
        if not isinstance(raw, dict):
            continue
        name = raw.get("action")
        if name not in VALID_ACTIONS:
            warnings.append(f"Ignored unsupported map action '{name}'.")
            continue

        known, unknown = _split_feature_ids(raw.get("feature_ids"), store)
        if unknown:
            warnings.append(
                f"Ignored {len(unknown)} unknown feature id(s) in '{name}': "
                + ", ".join(unknown[:5])
                + ("…" if len(unknown) > 5 else "")
            )

        # fit_bounds is the one action that is still meaningful without features:
        # it falls back to the analysis region.
        if name in {"highlight_features", "open_chart", "add_result_layer"} and not known:
            warnings.append(f"Dropped '{name}' because it referenced no known features.")
            continue

        if name == "highlight_features":
            actions.append({"action": name, "feature_ids": known, "label": raw.get("label")})

        elif name == "fit_bounds":
            bbox = _bbox_for(known, store) or region_bbox
            if bbox is None:
                warnings.append("Dropped 'fit_bounds': no geometry available.")
                continue
            actions.append({"action": name, "bbox": bbox, "feature_ids": known})

        elif name == "set_layer_visibility":
            layer = raw.get("layer")
            if layer not in LAYER_ENUM:
                warnings.append(f"Dropped 'set_layer_visibility': unknown layer '{layer}'.")
                continue
            actions.append({
                "action": name,
                "layer": layer,
                "visible": bool(raw.get("visible", True)),
            })

        elif name == "add_result_layer":
            actions.append({
                "action": name,
                "name": raw.get("name") or "Agent result",
                "geojson": _geojson_for(known, store),
                "feature_ids": known,
            })

        elif name == "open_feature":
            feature_id = known[0] if known else None
            if feature_id is None:
                warnings.append("Dropped 'open_feature': no known feature id.")
                continue
            actions.append({"action": name, "feature_id": feature_id})

        elif name == "open_chart":
            metric = raw.get("metric")
            if metric not in store.metrics:
                warnings.append(f"Dropped 'open_chart': unknown metric '{metric}'.")
                continue
            actions.append({"action": name, "feature_ids": known, "metric": metric})

    return actions, warnings


def _split_feature_ids(
    raw_ids: Any,
    store: DataStore,
) -> tuple[list[str], list[str]]:
    if not isinstance(raw_ids, list):
        return [], []
    known, unknown = [], []
    for value in raw_ids[:MAX_FEATURES_PER_ACTION]:
        if not isinstance(value, str):
            continue
        (known if store.feature(value) is not None else unknown).append(value)
    return known, unknown


def _bbox_for(feature_ids: list[str], store: DataStore) -> list[float] | None:
    bounds = [store.geometry(fid).bounds for fid in feature_ids if store.geometry(fid) is not None]
    if not bounds:
        return None
    return [
        min(b[0] for b in bounds),
        min(b[1] for b in bounds),
        max(b[2] for b in bounds),
        max(b[3] for b in bounds),
    ]


def _geojson_for(feature_ids: list[str], store: DataStore) -> dict[str, Any]:
    features = []
    for feature_id in feature_ids:
        feature = store.feature(feature_id)
        if feature is not None:
            features.append(feature.to_geojson())
    return {"type": "FeatureCollection", "features": features}
