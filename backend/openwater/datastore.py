"""Loads the demo snapshots and holds the spatial/temporal indices.

This is the only module that knows how data is stored. Everything above it
talks to the analysis functions in ``openwater.tools``, so the GeoJSON/CSV
backing can be swapped for PostGIS later without touching the agent or the API.
"""
from __future__ import annotations

import csv
import json
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
from pyproj import Transformer
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shapely_transform
from shapely.strtree import STRtree

from .config import GEOGRAPHIC_CRS, METRIC_CRS, get_settings
from .models import Feature, LayerName, Metric, Permit, Source

_TO_METRIC = Transformer.from_crs(GEOGRAPHIC_CRS, METRIC_CRS, always_xy=True)

LAYER_FILES: dict[LayerName, str] = {
    "admin": "admin.geojson",
    "rivers": "rivers.geojson",
    "lakes": "lakes.geojson",
    "reservoirs": "reservoirs.geojson",
    "stations": "stations.geojson",
    "reaches": "reaches.geojson",
    "gauges": "gauges.geojson",
    "groundwater": "groundwater.geojson",
    "utilities": "utilities.geojson",
    "districts": "districts.geojson",
    "settlements": "settlements.geojson",
    "permit_locations": "permit_locations.geojson",
}


def to_metric(geom: BaseGeometry) -> BaseGeometry:
    """Project a WGS84 geometry into the metric CRS used for distances/areas."""
    return shapely_transform(_TO_METRIC.transform, geom)


class DataStore:
    def __init__(self, seed_dir: Path) -> None:
        self.seed_dir = seed_dir
        self.features: dict[str, Feature] = {}
        self.by_layer: dict[str, list[Feature]] = {name: [] for name in LAYER_FILES}
        self.sources: dict[str, Source] = {}
        self.metrics: dict[str, Metric] = {}
        self.permits: dict[str, Permit] = {}
        self.observations = pd.DataFrame()

        self._shapes: dict[str, BaseGeometry] = {}
        self._metric_shapes: dict[str, BaseGeometry] = {}
        self._tree: STRtree | None = None
        self._tree_ids: list[str] = []

        # River-network topology, built from the reaches layer.
        self.next_down: dict[str, str] = {}
        self.upstream_of: dict[str, list[str]] = {}

        self._load()

    # -- loading ----------------------------------------------------------
    def _load(self) -> None:
        self._load_sources()
        self._load_metrics()
        self._load_features()
        self._load_observations()
        self._load_permits()
        self._build_index()
        self._build_topology()

    def _build_topology(self) -> None:
        """Index the reach network in both directions.

        ``next_down`` is one-to-one (a reach flows into exactly one reach);
        ``upstream_of`` is one-to-many, because a reach can be fed by several
        tributaries. Reaches whose downstream neighbour lies outside Armenia
        are dropped from the forward index, so a walk stops at the border
        rather than pointing at a feature that does not exist here.
        """
        for feature in self.by_layer.get("reaches", []):
            downstream = feature.properties.get("next_down_id")
            if not downstream or downstream not in self.features:
                continue
            self.next_down[feature.id] = downstream
            self.upstream_of.setdefault(downstream, []).append(feature.id)

    def _load_sources(self) -> None:
        path = self.seed_dir / "sources.json"
        if not path.exists():
            return
        for raw in json.loads(path.read_text()):
            source = Source(**raw)
            self.sources[source.id] = source

    def _load_metrics(self) -> None:
        path = self.seed_dir / "metrics.json"
        if not path.exists():
            return
        for raw in json.loads(path.read_text()):
            metric = Metric(**raw)
            self.metrics[metric.key] = metric

    def _load_features(self) -> None:
        for layer, filename in LAYER_FILES.items():
            path = self.seed_dir / filename
            if not path.exists():
                continue
            collection = json.loads(path.read_text())
            for raw in collection.get("features", []):
                props = dict(raw.get("properties") or {})
                feature = Feature(
                    id=props["id"],
                    kind=props["kind"],
                    layer=layer,
                    name=props.get("name") or props["id"],
                    name_hy=props.get("name_hy"),
                    geometry=raw["geometry"],
                    source_id=props["source_id"],
                    properties={
                        k: v
                        for k, v in props.items()
                        if k not in {"id", "kind", "layer", "name", "name_hy", "source_id"}
                    },
                )
                self.features[feature.id] = feature
                self.by_layer[layer].append(feature)

    def _load_observations(self) -> None:
        """Load every observations*.csv and concatenate.

        One file per upstream source, so adding a source is a new file rather
        than an edit to a shared one, and a failed fetch cannot corrupt data
        that already loaded.
        """
        columns = [
            "record_id", "feature_id", "metric", "timestamp", "value", "unit",
            "source_id", "status",
        ]
        frames = []
        for path in sorted(self.seed_dir.glob("observations*.csv")):
            frame = pd.read_csv(path, parse_dates=["timestamp"])
            # Keep NaN as NaN. A missing measurement must never become a zero.
            frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
            if "record_id" not in frame:
                frame["record_id"] = frame.apply(_observation_record_id, axis=1)
            frames.append(frame[columns])

        self.observations = (
            pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)
        )
        missing_ids = (
            self.observations["record_id"].isna()
            | self.observations["record_id"].astype(str).str.strip().eq("")
        )
        if missing_ids.any():
            raise ValueError("Every observation source row must have a record_id.")
        duplicated = self.observations["record_id"].duplicated(keep=False)
        if duplicated.any():
            examples = sorted(
                self.observations.loc[duplicated, "record_id"].astype(str).unique()
            )[:5]
            raise ValueError(
                "Observation record ids must be unique; duplicate id(s): "
                + ", ".join(examples)
                + ". Sources with multiple rows for one feature/metric/date must "
                "supply their own stable record_id."
            )

    def _load_permits(self) -> None:
        """Load permit records separately from observations.

        Licensed quantities are not measurements and must never enter the
        observation dataframe. CSV parsing is used here to preserve leading
        zeroes in permit numbers.
        """
        numeric = {
            "permitted_abstraction_m3_year",
            "permitted_abstraction_l_s",
            "permitted_discharge_m3_year",
            "permitted_discharge_l_s",
        }
        nullable_text = {"use_location", "discharge_resource_name"}
        for path in sorted(self.seed_dir.glob("permits*.csv")):
            with path.open(newline="", encoding="utf-8") as handle:
                for raw in csv.DictReader(handle):
                    values: dict[str, Any] = dict(raw)
                    values["id"] = values.pop("permit_id")
                    for key in numeric:
                        values[key] = float(values[key]) if values.get(key) else None
                    for key in nullable_text:
                        values[key] = values.get(key) or None
                    permit = Permit(**values)
                    if permit.id in self.permits:
                        raise ValueError(f"Duplicate permit id '{permit.id}' in {path}.")
                    self.permits[permit.id] = permit

    def _build_index(self) -> None:
        geoms: list[BaseGeometry] = []
        ids: list[str] = []
        for feature in self.features.values():
            geom = shape(feature.geometry)
            if geom.is_empty:
                continue
            if not geom.is_valid:
                geom = geom.buffer(0)
            self._shapes[feature.id] = geom
            self._metric_shapes[feature.id] = to_metric(geom)
            geoms.append(geom)
            ids.append(feature.id)
        self._tree = STRtree(geoms) if geoms else None
        self._tree_ids = ids

    # -- accessors --------------------------------------------------------
    def geometry(self, feature_id: str) -> BaseGeometry | None:
        return self._shapes.get(feature_id)

    def metric_geometry(self, feature_id: str) -> BaseGeometry | None:
        return self._metric_shapes.get(feature_id)

    def source(self, source_id: str) -> Source | None:
        return self.sources.get(source_id)

    def feature(self, feature_id: str) -> Feature | None:
        return self.features.get(feature_id)

    def permit(self, permit_id: str) -> Permit | None:
        return self.permits.get(permit_id)

    def layer_features(self, layers: Iterable[str] | None = None) -> list[Feature]:
        if layers is None:
            return list(self.features.values())
        wanted = set(layers)
        return [f for f in self.features.values() if f.layer in wanted]

    def candidate_ids(self, geom: BaseGeometry) -> list[str]:
        """Bounding-box prefilter via the R-tree. Callers do the exact test."""
        if self._tree is None:
            return []
        return [self._tree_ids[i] for i in self._tree.query(geom)]

    def observations_for(
        self,
        feature_ids: Iterable[str] | None = None,
        metric: str | None = None,
    ) -> pd.DataFrame:
        df = self.observations
        if df.empty:
            return df
        if feature_ids is not None:
            df = df[df["feature_id"].isin(list(feature_ids))]
        if metric is not None:
            df = df[df["metric"] == metric]
        return df

    def stats(self) -> dict[str, Any]:
        by_status: dict[str, int] = {}
        if not self.observations.empty:
            by_status = {
                str(k): int(v) for k, v in self.observations["status"].value_counts().items()
            }
        return {
            "features": len(self.features),
            "by_layer": {k: len(v) for k, v in self.by_layer.items()},
            "observations": int(len(self.observations)),
            "observations_by_status": by_status,
            "permits": len(self.permits),
            "sources": len(self.sources),
            "metrics": sorted(self.metrics),
            "time_range": self.observation_time_range(),
        }

    def observation_time_range(self) -> dict[str, str | None]:
        if self.observations.empty:
            return {"start": None, "end": None}
        ts = self.observations["timestamp"]
        return {
            "start": ts.min().date().isoformat(),
            "end": ts.max().date().isoformat(),
        }


@lru_cache(maxsize=1)
def get_store() -> DataStore:
    return DataStore(get_settings().seed_dir)


def _observation_record_id(row: pd.Series) -> str:
    """Stable identity for a source row without coupling it to file ordering."""
    timestamp = pd.Timestamp(row["timestamp"]).date().isoformat()
    identity = "\x1f".join(
        str(row[key]) for key in ("feature_id", "metric", "source_id")
    ) + "\x1f" + timestamp
    return "obs:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
