"""Loads spatial/temporal data from PostgreSQL/PostGIS (or seed snapshots) and
holds spatial, hydrological, and relational indices.

This is the single storage boundary: tools and API endpoints talk to DataStore
without caring whether backing rows came from PostGIS or flat seed snapshots.
"""
from __future__ import annotations

import csv
import hashlib
import json
import logging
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
from .models import (
    EntityRelation,
    Feature,
    LayerName,
    Metric,
    Permit,
    ResidentialDevelopment,
    Source,
    SourceStatus,
    TrustTier,
)

log = logging.getLogger(__name__)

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
    "residential_permits": "residential_permits.geojson",
}

# Sources whose portals are publicly queryable but publish no reuse license
# are served view-only and excluded from bulk CSV/GeoJSON redistribution.
NON_REDISTRIBUTABLE_SOURCES = {"src-yerevan-gis", "src-yerevan-groundwater"}


def infer_trust_tier(source_id: str, status: str) -> TrustTier:
    if status == "official":
        return "official"
    if status == "derived":
        return "derived"
    if source_id == "src-ghcn-daily":
        return "secondary_measured"
    if source_id in {"src-era5-precipitation", "src-glofas-discharge", "src-chirps-rainfall"}:
        return "secondary_modelled"
    return "secondary_geometry"


def derive_deep_source_url(
    feature_id: str,
    layer: str,
    props: dict[str, Any],
    source: Source | None,
) -> tuple[str | None, str | None, str | None]:
    """Return (upstream_id, deep_source_url, document_ref) for a feature."""
    if props.get("source_url"):
        return (
            props.get("upstream_id"),
            str(props["source_url"]),
            props.get("document_ref"),
        )
    base_url = source.url if source else None

    if layer == "settlements" and props.get("osm_id"):
        osm_id = str(props["osm_id"])
        return osm_id, f"https://www.openstreetmap.org/node/{osm_id}", f"OSM node/{osm_id}"

    if layer in {"lakes", "reservoirs"}:
        parts = feature_id.split(":")
        if len(parts) >= 3 and parts[-1].isdigit():
            osm_id = parts[-1]
            # Relations are generally < 20_000_000; ways are larger OSM ids.
            obj_type = "relation" if int(osm_id) < 20_000_000 else "way"
            return osm_id, f"https://www.openstreetmap.org/{obj_type}/{osm_id}", f"OSM {obj_type}/{osm_id}"

    if layer == "gauges":
        station_code = str(props.get("station_id") or feature_id.split(":")[-1]).upper()
        return (
            station_code,
            f"https://www.ncei.noaa.gov/pub/data/ghcn/daily/by_station/{station_code}.csv.gz",
            f"NOAA GHCN-Daily {station_code}",
        )

    if layer == "reaches":
        hyriv_id = feature_id.split(":")[-1]
        return (
            hyriv_id,
            "https://www.hydrosheds.org/products/hydrorivers",
            f"HydroRIVERS HYRIV_ID={hyriv_id}",
        )

    if layer == "rivers":
        return (
            feature_id,
            "https://www.openstreetmap.org/",
            f"OSM named waterway ({props.get('segment_count', 1)} segments)",
        )

    if layer == "permit_locations" and props.get("osm_id") and props.get("osm_type"):
        osm_type = str(props["osm_type"]).lower()
        osm_id = str(props["osm_id"])
        return osm_id, f"https://www.openstreetmap.org/{osm_type}/{osm_id}", f"OSM {osm_type}/{osm_id}"

    if layer == "utilities" and source and source.id == "src-aua-fountains":
        return feature_id, source.url, "AUA Acopian Center Yerevan Fountains Survey"

    if layer in {"districts", "utilities", "groundwater"} and source:
        return feature_id, source.url, source.name

    return feature_id, base_url, (source.name if source else None)


def to_metric(geom: BaseGeometry) -> BaseGeometry:
    """Project a WGS84 geometry into the metric CRS used for distances/areas."""
    return shapely_transform(_TO_METRIC.transform, geom)


class DataStore:
    def __init__(
        self,
        seed_dir: Path | None = None,
        *,
        database_url: str | None = None,
    ) -> None:
        self.seed_dir = seed_dir or get_settings().seed_dir
        self.database_url = database_url
        self.backend_mode: str = "seed"

        self.features: dict[str, Feature] = {}
        self.by_layer: dict[str, list[Feature]] = {name: [] for name in LAYER_FILES}
        self.sources: dict[str, Source] = {}
        self.metrics: dict[str, Metric] = {}
        self.permits: dict[str, Permit] = {}
        self.residential_developments: dict[str, ResidentialDevelopment] = {}
        self.relations: list[EntityRelation] = []
        self.relations_from: dict[str, list[EntityRelation]] = {}
        self.relations_to: dict[str, list[EntityRelation]] = {}
        self.observations = pd.DataFrame()

        self._shapes: dict[str, BaseGeometry] = {}
        self._metric_shapes: dict[str, BaseGeometry] = {}
        self._tree: STRtree | None = None
        self._tree_ids: list[str] = []

        # River-network topology, built from the reaches layer.
        self.next_down: dict[str, str] = {}
        self.upstream_of: dict[str, list[str]] = {}

        if database_url and self._try_load_from_postgis(database_url):
            self.backend_mode = "postgis"
        else:
            self._load_from_seed()
            self.backend_mode = "seed"

        self._build_index()
        self._build_topology()
        self._index_relations()

    @classmethod
    def from_database(cls, database_url: str, fallback_seed_dir: Path | None = None) -> "DataStore":
        return cls(seed_dir=fallback_seed_dir, database_url=database_url)

    # -- PostGIS loading --------------------------------------------------
    def _try_load_from_postgis(self, database_url: str) -> bool:
        try:
            from .db.database import get_connection
        except Exception as exc:  # pragma: no cover
            log.warning("PostGIS driver unavailable (%s); falling back to seed files.", exc)
            return False

        try:
            with get_connection(database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT to_regclass('public.entities') AS tbl;"
                    )
                    if not (cur.fetchone() or {}).get("tbl"):
                        return False
                    cur.execute("SELECT COUNT(*) AS n FROM entities;")
                    if int((cur.fetchone() or {}).get("n", 0)) == 0:
                        return False

                    # Sources
                    cur.execute("SELECT * FROM sources ORDER BY id;")
                    for row in cur.fetchall():
                        src = Source(**row)
                        self.sources[src.id] = src

                    # Metrics
                    cur.execute("SELECT * FROM metrics ORDER BY key;")
                    for row in cur.fetchall():
                        metric = Metric(**row)
                        self.metrics[metric.key] = metric

                    # Entities
                    cur.execute(
                        """
                        SELECT id, kind, layer, name, name_hy,
                               ST_AsGeoJSON(geom) AS geom_json,
                               source_id, status, trust_tier,
                               upstream_id, source_url, document_ref,
                               retrieved_at, properties
                        FROM entities
                        ORDER BY layer, id;
                        """
                    )
                    for row in cur.fetchall():
                        layer = row["layer"]
                        if layer not in self.by_layer:
                            continue
                        props = dict(row.get("properties") or {})
                        feat = Feature(
                            id=row["id"],
                            kind=row["kind"],
                            layer=layer,
                            name=row["name"],
                            name_hy=row["name_hy"],
                            geometry=json.loads(row["geom_json"]),
                            source_id=row["source_id"],
                            status=row["status"],
                            trust_tier=row["trust_tier"],
                            upstream_id=row["upstream_id"],
                            source_url=row["source_url"],
                            document_ref=row["document_ref"],
                            retrieved_at=row["retrieved_at"],
                            properties=props,
                        )
                        self.features[feat.id] = feat
                        self.by_layer[layer].append(feat)

                    # Observations
                    cur.execute(
                        """
                        SELECT record_id, feature_id, metric, timestamp,
                               value, unit, source_id, status
                        FROM observations;
                        """
                    )
                    obs_rows = cur.fetchall()
                    obs_cols = [
                        "record_id", "feature_id", "metric", "timestamp",
                        "value", "unit", "source_id", "status",
                    ]
                    if obs_rows:
                        df = pd.DataFrame(obs_rows, columns=obs_cols)
                        df["timestamp"] = pd.to_datetime(df["timestamp"])
                        df["value"] = pd.to_numeric(df["value"], errors="coerce")
                        self.observations = df
                    else:
                        self.observations = pd.DataFrame(columns=obs_cols)

                    # Permits
                    cur.execute("SELECT * FROM permits ORDER BY id;")
                    for row in cur.fetchall():
                        row.pop("batch_id", None)
                        permit = Permit(**row)
                        self.permits[permit.id] = permit

                    # Residential developments
                    cur.execute("SELECT * FROM residential_developments ORDER BY permit_year DESC, id;")
                    for row in cur.fetchall():
                        row.pop("batch_id", None)
                        dev = ResidentialDevelopment(**row)
                        self.residential_developments[dev.id] = dev

                    # Entity relations
                    cur.execute("SELECT * FROM entity_relations ORDER BY id;")
                    for row in cur.fetchall():
                        row.pop("batch_id", None)
                        self.relations.append(EntityRelation(**row))

            log.info(
                "Loaded DataStore from PostGIS: %d features, %d observations, %d permits, %d residential devs, %d relations",
                len(self.features),
                len(self.observations),
                len(self.permits),
                len(self.residential_developments),
                len(self.relations),
            )
            return True
        except Exception as exc:
            log.warning("Could not load from PostGIS (%s); falling back to seed files.", exc)
            self.features.clear()
            for v in self.by_layer.values():
                v.clear()
            self.sources.clear()
            self.metrics.clear()
            self.permits.clear()
            self.residential_developments.clear()
            self.relations.clear()
            self.observations = pd.DataFrame()
            return False

    # -- Seed-file loading ------------------------------------------------
    def _load_from_seed(self) -> None:
        self._load_sources()
        self._load_metrics()
        self._load_features()
        self._load_observations()
        self._load_permits()
        self._load_residential_developments()
        self._load_relations()

    def _build_topology(self) -> None:
        for feature in self.by_layer.get("reaches", []):
            downstream = feature.properties.get("next_down_id")
            if not downstream or downstream not in self.features:
                continue
            self.next_down[feature.id] = downstream
            self.upstream_of.setdefault(downstream, []).append(feature.id)

    def _index_relations(self) -> None:
        self.relations_from.clear()
        self.relations_to.clear()
        for rel in self.relations:
            self.relations_from.setdefault(rel.from_entity_id, []).append(rel)
            self.relations_to.setdefault(rel.to_entity_id, []).append(rel)

    def _load_sources(self) -> None:
        path = self.seed_dir / "sources.json"
        if not path.exists():
            return
        for raw in json.loads(path.read_text(encoding="utf-8")):
            raw = dict(raw)
            raw.setdefault("trust_tier", infer_trust_tier(raw["id"], raw["status"]))
            raw.setdefault("redistributable", raw["id"] not in NON_REDISTRIBUTABLE_SOURCES)
            source = Source(**raw)
            self.sources[source.id] = source

    def _load_metrics(self) -> None:
        path = self.seed_dir / "metrics.json"
        if not path.exists():
            return
        for raw in json.loads(path.read_text(encoding="utf-8")):
            metric = Metric(**raw)
            self.metrics[metric.key] = metric

    def _load_features(self) -> None:
        core_keys = {
            "id", "kind", "layer", "name", "name_hy", "source_id",
            "status", "trust_tier", "upstream_id", "source_url", "document_ref", "retrieved_at",
        }
        for layer, filename in LAYER_FILES.items():
            path = self.seed_dir / filename
            if not path.exists():
                continue
            collection = json.loads(path.read_text(encoding="utf-8"))
            for raw in collection.get("features", []):
                props = dict(raw.get("properties") or {})
                source = self.sources.get(props["source_id"])
                status: SourceStatus = props.get("status") or (source.status if source else "secondary")
                trust_tier: TrustTier = props.get("trust_tier") or (
                    source.trust_tier if source else infer_trust_tier(props["source_id"], status)
                )
                upstream_id, source_url, doc_ref = derive_deep_source_url(
                    props["id"], layer, props, source
                )
                retrieved_at = props.get("retrieved_at") or (source.retrieved_at if source else None)
                feature = Feature(
                    id=props["id"],
                    kind=props["kind"],
                    layer=layer,
                    name=props.get("name") or props["id"],
                    name_hy=props.get("name_hy"),
                    geometry=raw["geometry"],
                    source_id=props["source_id"],
                    status=status,
                    trust_tier=trust_tier,
                    upstream_id=upstream_id,
                    source_url=source_url,
                    document_ref=doc_ref,
                    retrieved_at=retrieved_at,
                    properties={k: v for k, v in props.items() if k not in core_keys},
                )
                self.features[feature.id] = feature
                self.by_layer[layer].append(feature)

    def _load_observations(self) -> None:
        columns = [
            "record_id", "feature_id", "metric", "timestamp", "value", "unit",
            "source_id", "status",
        ]
        frames = []
        for path in sorted(self.seed_dir.glob("observations*.csv")):
            frame = pd.read_csv(path, parse_dates=["timestamp"])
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
        numeric = {
            "permitted_abstraction_m3_year",
            "permitted_abstraction_l_s",
            "permitted_discharge_m3_year",
            "permitted_discharge_l_s",
        }
        nullable_text = {"use_location", "discharge_resource_name", "source_url"}
        for path in sorted(self.seed_dir.glob("permits*.csv")):
            with path.open(newline="", encoding="utf-8") as handle:
                for raw in csv.DictReader(handle):
                    values: dict[str, Any] = dict(raw)
                    values["id"] = values.pop("permit_id")
                    for key in numeric:
                        values[key] = float(values[key]) if values.get(key) else None
                    for key in nullable_text:
                        values[key] = values.get(key) or None
                    if not values.get("source_url"):
                        src = self.sources.get(values["source_id"])
                        values["source_url"] = src.url if src else None
                    permit = Permit(**values)
                    if permit.id in self.permits:
                        raise ValueError(f"Duplicate permit id '{permit.id}' in {path}.")
                    self.permits[permit.id] = permit

    def _load_residential_developments(self) -> None:
        path = self.seed_dir / "residential_developments.json"
        if not path.exists():
            return
        for raw in json.loads(path.read_text(encoding="utf-8")):
            dev = ResidentialDevelopment(**raw)
            self.residential_developments[dev.id] = dev

    def _load_relations(self) -> None:
        path = self.seed_dir / "entity_relations.json"
        if not path.exists():
            return
        for raw in json.loads(path.read_text(encoding="utf-8")):
            self.relations.append(EntityRelation(**raw))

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

    def residential_development(self, dev_id: str) -> ResidentialDevelopment | None:
        return self.residential_developments.get(dev_id)

    def is_official_feature(self, feature: Feature) -> bool:
        if feature.status == "official":
            return True
        src = self.sources.get(feature.source_id)
        return bool(src and src.status == "official")

    def layer_features(
        self,
        layers: Iterable[str] | None = None,
        *,
        official_only: bool = False,
    ) -> list[Feature]:
        if layers is None:
            items = list(self.features.values())
        else:
            wanted = set(layers)
            items = [f for f in self.features.values() if f.layer in wanted]
        if official_only:
            items = [f for f in items if self.is_official_feature(f)]
        return items

    def candidate_ids(self, geom: BaseGeometry) -> list[str]:
        if self._tree is None:
            return []
        return [self._tree_ids[i] for i in self._tree.query(geom)]

    def observations_for(
        self,
        feature_ids: Iterable[str] | None = None,
        metric: str | None = None,
        *,
        official_only: bool = False,
    ) -> pd.DataFrame:
        df = self.observations
        if df.empty:
            return df
        if feature_ids is not None:
            df = df[df["feature_id"].isin(list(feature_ids))]
        if metric is not None:
            df = df[df["metric"] == metric]
        if official_only:
            df = df[df["status"] == "official"]
        return df

    def mvt_tile(
        self,
        layer: str,
        z: int,
        x: int,
        y: int,
        *,
        official_only: bool = False,
    ) -> bytes:
        if not self.database_url or self.backend_mode != "postgis":
            return b""
        from .db.database import get_mvt_tile
        return get_mvt_tile(self.database_url, layer, z, x, y, official_only=official_only)

    def stats(self) -> dict[str, Any]:
        by_status: dict[str, int] = {}
        if not self.observations.empty:
            by_status = {
                str(k): int(v) for k, v in self.observations["status"].value_counts().items()
            }
        return {
            "backend": self.backend_mode,
            "features": len(self.features),
            "by_layer": {k: len(v) for k, v in self.by_layer.items()},
            "observations": int(len(self.observations)),
            "observations_by_status": by_status,
            "permits": len(self.permits),
            "residential_developments": len(self.residential_developments),
            "relations": len(self.relations),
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
    settings = get_settings()
    return DataStore(
        seed_dir=settings.seed_dir,
        database_url=settings.database_url or None,
    )


def _observation_record_id(row: pd.Series) -> str:
    """Stable identity for a source row without coupling it to file ordering."""
    timestamp = pd.Timestamp(row["timestamp"]).date().isoformat()
    identity = "\x1f".join(
        str(row[key]) for key in ("feature_id", "metric", "source_id")
    ) + "\x1f" + timestamp
    return "obs:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
