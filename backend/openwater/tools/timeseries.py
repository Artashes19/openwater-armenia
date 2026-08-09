"""Deterministic time-series aggregation, trend and comparison.

Missing measurements stay missing. Nothing here substitutes zero for absent
data, and every aggregate reports how many observations it was computed from.
"""
from __future__ import annotations

from typing import Any, Sequence

import numpy as np
import pandas as pd

from ..datastore import DataStore

# Below this many points an aggregate is reported but flagged as thin.
MIN_POINTS_FOR_CONFIDENCE = 5

# At or below this many points, return the actual dated values alongside the
# aggregate. Without them the caller has to infer which value belongs to which
# date, and gets it wrong — misattributing official figures to the wrong year.
MAX_POINTS_TO_INLINE = 20

# A series whose gaps vary by more than this factor is mixing cadences (for
# example annual year-end figures with a daily spot reading), which makes a
# plain mean misleading.
IRREGULAR_CADENCE_FACTOR = 10.0


def _parse_date(value: str | None) -> pd.Timestamp | None:
    if value in (None, ""):
        return None
    return pd.Timestamp(value)


def _summarise(frame: pd.DataFrame) -> dict[str, Any]:
    """Aggregate one feature-metric slice. Returns nulls, never zeros."""
    values = frame["value"].dropna()
    if values.empty:
        return {
            "n_observations": int(len(frame)),
            "n_values": 0,
            "mean": None,
            "min": None,
            "max": None,
            "available": False,
            "record_ids": [],
            "source_ids": [],
        }
    support = frame.loc[values.index]
    return {
        "n_observations": int(len(frame)),
        "n_values": int(len(values)),
        "mean": round(float(values.mean()), 4),
        "min": round(float(values.min()), 4),
        "max": round(float(values.max()), 4),
        "available": True,
        "record_ids": support["record_id"].astype(str).tolist(),
        "source_ids": sorted(support["source_id"].astype(str).unique().tolist()),
    }


def _linear_trend(frame: pd.DataFrame) -> dict[str, Any]:
    """Ordinary least-squares slope in units per day."""
    clean = frame.dropna(subset=["value"]).sort_values("timestamp")
    if len(clean) < 2:
        return {"slope_per_day": None, "n_values": int(len(clean)), "available": False}
    days = (clean["timestamp"] - clean["timestamp"].min()).dt.total_seconds() / 86400.0
    slope, _intercept = np.polyfit(days.to_numpy(), clean["value"].to_numpy(), 1)
    return {
        "slope_per_day": round(float(slope), 6),
        "n_values": int(len(clean)),
        "available": True,
    }


def _status_summary(frame: pd.DataFrame) -> dict[str, int]:
    if frame.empty:
        return {}
    return {str(k): int(v) for k, v in frame["status"].value_counts().items()}


def _inline_points(frame: pd.DataFrame) -> list[dict[str, Any]] | None:
    """The actual dated values, for series short enough to quote in full."""
    clean = frame.dropna(subset=["value"]).sort_values("timestamp")
    if clean.empty or len(clean) > MAX_POINTS_TO_INLINE:
        return None
    return [
        {
            "record_id": row.record_id,
            "timestamp": row.timestamp.date().isoformat(),
            "value": round(float(row.value), 4),
            "unit": row.unit,
            "source_id": row.source_id,
            "status": row.status,
        }
        for row in clean.itertuples()
    ]


def _cadence_note(frame: pd.DataFrame) -> str | None:
    """Warn when a series mixes sampling rates, which a mean would hide."""
    clean = frame.dropna(subset=["value"]).sort_values("timestamp")
    if len(clean) < 3:
        return None
    gaps = clean["timestamp"].diff().dt.days.dropna()
    gaps = gaps[gaps > 0]
    if len(gaps) < 2 or gaps.min() <= 0:
        return None
    if gaps.max() / gaps.min() < IRREGULAR_CADENCE_FACTOR:
        return None
    return (
        f"Sampling is irregular: gaps range from {int(gaps.min())} to {int(gaps.max())} "
        "days, so this series mixes cadences (for example annual figures with a "
        "recent spot reading). Quote individual dated values rather than the mean."
    )


RANKABLE = {"mean", "max", "min", "n_values"}

# Beyond this, two compared values are far enough apart in time that calling
# their difference a comparison is misleading.
MAX_ALIGNED_GAP_DAYS = 45


def aggregate_timeseries(
    store: DataStore,
    feature_ids: Sequence[str],
    metric: str,
    start: str | None = None,
    end: str | None = None,
    rank_by: str = "mean",
    rank_descending: bool = True,
) -> dict[str, Any]:
    """Per-feature aggregate, linear trend and explicit rank for one metric.

    Results carry a ``rank`` so "which of these is largest" is answered here
    rather than by the model scanning the list and picking one — selection over
    numbers is arithmetic too.
    """
    metric_info = store.metrics.get(metric)
    unit = metric_info.unit if metric_info else ""

    df = store.observations_for(feature_ids, metric)
    start_ts, end_ts = _parse_date(start), _parse_date(end)
    if not df.empty:
        if start_ts is not None:
            df = df[df["timestamp"] >= start_ts]
        if end_ts is not None:
            df = df[df["timestamp"] <= end_ts]

    results: list[dict[str, Any]] = []
    no_data: list[str] = []
    source_ids: set[str] = set()

    for feature_id in feature_ids:
        feature = store.feature(feature_id)
        if feature is None:
            continue
        slice_ = df[df["feature_id"] == feature_id] if not df.empty else df
        if slice_.empty:
            no_data.append(feature_id)
            results.append(
                {
                    "feature_id": feature_id,
                    "feature_name": feature.name,
                    "source_id": feature.source_id,
                    "metric": metric,
                    "unit": unit,
                    "available": False,
                    "reason": "No observations for this metric in the selected window.",
                }
            )
            continue
        source_ids.update(slice_["source_id"].unique().tolist())
        record = {
            "feature_id": feature_id,
            "feature_name": feature.name,
            "source_id": feature.source_id,
            "metric": metric,
            "unit": unit,
            **_summarise(slice_),
            "trend": _linear_trend(slice_),
            "first_observation": slice_["timestamp"].min().date().isoformat(),
            "last_observation": slice_["timestamp"].max().date().isoformat(),
            "observation_status_counts": _status_summary(slice_),
        }
        # Short series are quoted in full so the caller never has to guess which
        # value belongs to which date.
        points = _inline_points(slice_)
        if points is not None:
            record["points"] = points
        if (note := _cadence_note(slice_)) is not None:
            record["cadence_warning"] = note
        results.append(record)

    # Rank deterministically. Features without data are unranked rather than
    # ranked last, which would imply they came bottom on the measurement.
    key = rank_by if rank_by in RANKABLE else "mean"
    ranked = sorted(
        (r for r in results if r.get("available") and r.get(key) is not None),
        key=lambda r: r[key],
        reverse=bool(rank_descending),
    )
    for position, record in enumerate(ranked, start=1):
        record["rank"] = position
    for record in results:
        record.setdefault("rank", None)

    notes: list[str] = []
    if ranked:
        direction = "highest" if rank_descending else "lowest"
        notes.append(
            f"'rank' orders features by {key}, {direction} first. Rank 1 is "
            f"{ranked[0]['feature_name']}. Features with no data are unranked, "
            "not ranked last."
        )
    if no_data:
        notes.append(
            f"{len(no_data)} of {len(feature_ids)} features have no {metric} data in this "
            "window and are reported as not available, not as zero."
        )
    thin = [r for r in results if r.get("available") and r.get("n_values", 0) < MIN_POINTS_FOR_CONFIDENCE]
    if thin:
        notes.append(
            f"{len(thin)} features have fewer than {MIN_POINTS_FOR_CONFIDENCE} values; "
            "their aggregates are weakly supported."
        )
    if any("points" in r for r in results):
        notes.append(
            "Short series include a 'points' list of the exact dated values. Quote "
            "those directly; do not infer which value belongs to which date."
        )
    for record in results:
        if (warning := record.get("cadence_warning")) and warning not in notes:
            notes.append(warning)
    _note_simulated(store, source_ids, notes)

    return {
        "operation": "aggregate_timeseries",
        "metric": metric,
        "unit": unit,
        "window": {"start": start, "end": end},
        "count": len(results),
        "features_with_data": len(results) - len(no_data),
        "features_without_data": len(no_data),
        "results": results,
        "source_ids": sorted(source_ids),
        "notes": notes,
    }


def compare_periods(
    store: DataStore,
    feature_ids: Sequence[str],
    metric: str,
    period_days: int = 30,
    anchor_end: str | None = None,
    recent_start: str | None = None,
    recent_end: str | None = None,
    previous_start: str | None = None,
    previous_end: str | None = None,
    stable_threshold_pct: float = 1.0,
) -> dict[str, Any]:
    """Compare a recent window against the preceding one, per feature.

    Either give the four explicit bounds, or give ``period_days`` and let the
    windows be derived backwards from ``anchor_end`` (default: the most recent
    observation of this metric).
    """
    metric_info = store.metrics.get(metric)
    unit = metric_info.unit if metric_info else ""

    all_metric = store.observations_for(feature_ids, metric)
    if all_metric.empty:
        return {
            "operation": "compare_periods",
            "metric": metric,
            "count": 0,
            "results": [],
            "source_ids": [],
            "notes": [f"No {metric} observations exist for the requested features."],
        }

    windows = _resolve_windows(
        all_metric, period_days, anchor_end,
        recent_start, recent_end, previous_start, previous_end,
    )
    r_start, r_end, p_start, p_end = windows

    results: list[dict[str, Any]] = []
    source_ids: set[str] = set()
    incomparable: list[str] = []

    for feature_id in feature_ids:
        feature = store.feature(feature_id)
        if feature is None:
            continue
        slice_ = all_metric[all_metric["feature_id"] == feature_id]
        recent = slice_[(slice_["timestamp"] >= r_start) & (slice_["timestamp"] <= r_end)]
        previous = slice_[(slice_["timestamp"] >= p_start) & (slice_["timestamp"] <= p_end)]
        source_ids.update(slice_["source_id"].unique().tolist())

        recent_stats = _summarise(recent)
        previous_stats = _summarise(previous)

        if recent_stats["available"] and previous_stats["available"]:
            change = recent_stats["mean"] - previous_stats["mean"]
            base = abs(previous_stats["mean"])
            change_pct = round(change / base * 100.0, 3) if base > 0 else None
            if change_pct is None:
                direction = "increase" if change > 0 else "decline" if change < 0 else "stable"
            elif abs(change_pct) < stable_threshold_pct:
                direction = "stable"
            else:
                direction = "increase" if change > 0 else "decline"
        else:
            change = None
            change_pct = None
            direction = "not_available"
            incomparable.append(feature_id)

        results.append(
            {
                "feature_id": feature_id,
                "feature_name": feature.name,
                "source_id": feature.source_id,
                "metric": metric,
                "unit": unit,
                "recent": recent_stats,
                "previous": previous_stats,
                "change": round(change, 4) if change is not None else None,
                "change_pct": change_pct,
                "direction": direction,
                "observation_status_counts": _status_summary(slice_),
            }
        )

    # Largest declines first, then largest increases, then unavailable.
    def sort_key(record: dict[str, Any]) -> tuple[int, float]:
        if record["change_pct"] is None:
            return (1, 0.0)
        return (0, record["change_pct"])

    results.sort(key=sort_key)

    declines = [r for r in results if r["direction"] == "decline"]
    increases = [r for r in results if r["direction"] == "increase"]

    notes: list[str] = []
    if incomparable:
        notes.append(
            f"{len(incomparable)} of {len(results)} features lack data in one or both "
            "periods and are reported as not comparable, not as no change."
        )
    notes.append(
        f"'Stable' means a change smaller than {stable_threshold_pct}% of the previous mean."
    )
    comparable = len(results) - len(incomparable)
    if comparable > 1 and max(len(declines), len(increases)) == comparable:
        notes.append(
            "Every comparable feature moved the same way. Consecutive windows share a "
            "seasonal signal, so this is likely the seasonal cycle rather than a "
            "site-specific change. Compare the same window a year earlier to separate them."
        )
    _note_simulated(store, source_ids, notes)

    return {
        "operation": "compare_periods",
        "metric": metric,
        "unit": unit,
        "recent_period": {"start": r_start.date().isoformat(), "end": r_end.date().isoformat()},
        "previous_period": {"start": p_start.date().isoformat(), "end": p_end.date().isoformat()},
        "period_days": int((r_end - r_start).days) + 1,
        "count": len(results),
        "n_declines": len(declines),
        "n_increases": len(increases),
        "n_not_comparable": len(incomparable),
        "results": results,
        "source_ids": sorted(source_ids),
        "notes": notes,
    }


def _resolve_windows(
    frame: pd.DataFrame,
    period_days: int,
    anchor_end: str | None,
    recent_start: str | None,
    recent_end: str | None,
    previous_start: str | None,
    previous_end: str | None,
) -> tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]:
    explicit = [recent_start, recent_end, previous_start, previous_end]
    if all(v not in (None, "") for v in explicit):
        return (
            _parse_date(recent_start),
            _parse_date(recent_end),
            _parse_date(previous_start),
            _parse_date(previous_end),
        )

    end = _parse_date(anchor_end) or frame["timestamp"].max()
    period = pd.Timedelta(days=int(period_days))
    r_end = end
    r_start = end - period + pd.Timedelta(days=1)
    p_end = r_start - pd.Timedelta(days=1)
    p_start = p_end - period + pd.Timedelta(days=1)
    return r_start, r_end, p_start, p_end


def compare_metrics(
    store: DataStore,
    left_feature_id: str,
    left_metric: str,
    right_feature_id: str,
    right_metric: str,
    left_date: str | None = None,
    right_date: str | None = None,
    tolerance_days: int = 31,
) -> dict[str, Any]:
    """Compare two individual values and return the difference.

    Exists so the model never subtracts. An answer like "Lake Sevan is 1.07 m
    below its legally required level" must come from here, with both operands
    carrying their own date, unit, record and source — not from the model doing
    arithmetic on two numbers it read out of separate tool results.
    """
    left = _resolve_point(store, left_feature_id, left_metric, left_date, tolerance_days)
    right = _resolve_point(store, right_feature_id, right_metric, right_date, tolerance_days)

    notes: list[str] = []
    difference: float | None = None
    percent: float | None = None
    unit = left.get("unit") or right.get("unit") or ""
    comparable = True

    if not left["available"] or not right["available"]:
        comparable = False
        missing = [s["label"] for s in (left, right) if not s["available"]]
        notes.append(
            f"No value available for {', '.join(missing)}, so no difference is "
            "reported. This is missing data, not a difference of zero."
        )
    elif left["unit"] != right["unit"]:
        # Subtracting metres from million cubic metres is meaningless.
        comparable = False
        notes.append(
            f"Units differ ({left['unit']} vs {right['unit']}), so these two "
            "values cannot be subtracted. Compare quantities of the same kind."
        )
    else:
        difference = round(left["value"] - right["value"], 6)
        # A percentage is only meaningful comparing like with like. The gap
        # between a lake level and its required level is 1.07 m on a ~1900 m
        # datum; calling that "0.06%" would be actively misleading.
        if left_metric == right_metric and right["value"] not in (0, None):
            percent = round(difference / abs(right["value"]) * 100.0, 4)
        else:
            notes.append(
                "The two sides are different metrics, so only the absolute "
                "difference is meaningful; no percentage is reported."
            )

    for side in (left, right):
        if side["available"] and side.get("matched_date") != side.get("requested_date"):
            if side.get("requested_date"):
                notes.append(
                    f"{side['label']}: nearest value is dated {side['matched_date']}, "
                    f"not the requested {side['requested_date']}."
                )

    # Two sides taken from different moments are not a like-for-like comparison.
    # This bites hardest when no dates are given and each side independently
    # takes its latest: a 2026 lake level against a 2025 legal target looks
    # authoritative and is meaningless.
    date_gap_days: int | None = None
    if left["available"] and right["available"]:
        gap = abs(_parse_date(left["matched_date"]) - _parse_date(right["matched_date"]))
        date_gap_days = int(gap.days)
        if date_gap_days > MAX_ALIGNED_GAP_DAYS:
            notes.append(
                f"The two values are {date_gap_days} days apart "
                f"({left['matched_date']} vs {right['matched_date']}), so this is not a "
                "like-for-like comparison. Say so, or re-run with matching dates. "
                "A target that changes year on year must be compared against the same "
                "year's value."
            )

    source_ids = sorted({s["source_id"] for s in (left, right) if s.get("source_id")})
    statuses = {s.get("status") for s in (left, right) if s.get("status")}
    if statuses == {"official", "secondary"}:
        notes.append(
            "One side is official and the other is modelled; say so rather than "
            "describing both the same way."
        )
    _note_simulated(store, set(source_ids), notes)

    return {
        "operation": "compare_metrics",
        "left": left,
        "right": right,
        "difference": difference,
        "absolute_difference": abs(difference) if difference is not None else None,
        "difference_description": (
            f"left minus right, in {unit}" if comparable else "not computed"
        ),
        "percent_difference": percent,
        "unit": unit,
        "comparable": comparable,
        "date_gap_days": date_gap_days,
        "dates_aligned": (date_gap_days is not None and date_gap_days <= MAX_ALIGNED_GAP_DAYS),
        "source_ids": source_ids,
        "notes": notes,
    }


def _resolve_point(
    store: DataStore,
    feature_id: str,
    metric: str,
    when: str | None,
    tolerance_days: int,
) -> dict[str, Any]:
    """Pick the single observation a comparison side refers to."""
    feature = store.feature(feature_id)
    label = f"{feature.name} {metric}" if feature else f"{feature_id} {metric}"
    base: dict[str, Any] = {
        "feature_id": feature_id,
        "feature_name": feature.name if feature else None,
        "metric": metric,
        "label": label,
        "requested_date": when,
        "available": False,
    }
    if feature is None:
        base["reason"] = f"Unknown feature '{feature_id}'."
        return base

    frame = store.observations_for([feature_id], metric).dropna(subset=["value"])
    if frame.empty:
        base["reason"] = f"No {metric} observations for {feature.name}."
        return base

    frame = frame.sort_values("timestamp")
    if when:
        target = _parse_date(when)
        gaps = (frame["timestamp"] - target).abs()
        best = gaps.idxmin()
        if gaps.loc[best] > pd.Timedelta(days=int(tolerance_days)):
            base["reason"] = (
                f"Nearest {metric} value for {feature.name} is "
                f"{gaps.loc[best].days} days from {when}, beyond the "
                f"{tolerance_days}-day tolerance."
            )
            return base
        row = frame.loc[best]
    else:
        row = frame.iloc[-1]

    base.update({
        "available": True,
        "record_id": row["record_id"],
        "value": round(float(row["value"]), 6),
        "unit": row["unit"],
        "matched_date": row["timestamp"].date().isoformat(),
        "source_id": row["source_id"],
        "status": row["status"],
    })
    return base


def compare_regions(
    store: DataStore,
    region_a: dict[str, Any],
    region_b: dict[str, Any],
    metric: str,
    layers: Sequence[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    label_a: str = "Region A",
    label_b: str = "Region B",
) -> dict[str, Any]:
    """Aggregate one metric across every feature in each of two regions."""
    from .spatial import features_in_region  # local import avoids a cycle

    layers = list(layers) if layers else ["stations"]
    sides: list[dict[str, Any]] = []
    source_ids: set[str] = set()

    for region, label in ((region_a, label_a), (region_b, label_b)):
        inside = features_in_region(store, region, layers=layers, limit=1000)
        feature_ids = [f["id"] for f in inside["features"]]
        agg = aggregate_timeseries(store, feature_ids, metric, start, end)
        source_ids.update(agg["source_ids"])
        source_ids.update(inside["source_ids"])

        means = [r["mean"] for r in agg["results"] if r.get("mean") is not None]
        sides.append(
            {
                "label": label,
                "feature_count": len(feature_ids),
                "feature_ids": feature_ids,
                "features_with_data": agg["features_with_data"],
                "features_without_data": agg["features_without_data"],
                "mean_of_feature_means": round(float(np.mean(means)), 4) if means else None,
                "available": bool(means),
                "per_feature": agg["results"],
            }
        )

    a, b = sides
    if a["available"] and b["available"]:
        difference = round(a["mean_of_feature_means"] - b["mean_of_feature_means"], 4)
    else:
        difference = None

    notes = [
        "Each side is the unweighted mean of per-feature means; features with no "
        "data are excluded from the mean rather than counted as zero.",
    ]
    if difference is None:
        notes.append("At least one region has no usable data, so no difference is reported.")
    _note_simulated(store, source_ids, notes)

    return {
        "operation": "compare_regions",
        "metric": metric,
        "unit": store.metrics[metric].unit if metric in store.metrics else "",
        "window": {"start": start, "end": end},
        "regions": sides,
        "difference_a_minus_b": difference,
        "source_ids": sorted(source_ids),
        "notes": notes,
    }


def _note_simulated(store: DataStore, source_ids: set[str], notes: list[str]) -> None:
    simulated = sorted(
        sid for sid in source_ids
        if (src := store.source(sid)) is not None and src.status == "simulated"
    )
    if simulated:
        notes.append(
            "Values come from simulated sources ("
            + ", ".join(simulated)
            + ") and must be labelled as simulated in the answer."
        )
