"""Deterministic graph traversal over the typed entity_relations table.

Answers multi-hop questions like:
- "Where is water from Lake Sevan / Kechut Reservoir / Azat Reservoir directed?"
- "Which water supply infrastructure and districts are linked to Defanse Housing?"
- "What upstream rivers drain into this reservoir, and which marzes does it serve?"
"""
from __future__ import annotations

from collections import deque
from typing import Any, Iterable

from ..datastore import DataStore


def trace_entity_relations(
    store: DataStore,
    entity_id: str,
    direction: str = "both",
    relation_types: Iterable[str] | None = None,
    max_depth: int = 3,
    official_only: bool = False,
    limit: int = 80,
) -> dict[str, Any]:
    """Walk the typed entity_relations graph from an entity."""
    origin = store.feature(entity_id)
    if origin is None:
        return {"error": f"Unknown entity '{entity_id}'."}

    direction = direction if direction in {"outgoing", "incoming", "both"} else "both"
    max_depth = max(1, min(int(max_depth), 6))
    wanted_types = set(relation_types) if relation_types else None

    visited_entities: dict[str, int] = {entity_id: 0}
    queue: deque[tuple[str, int]] = deque([(entity_id, 0)])
    edges_out: list[dict[str, Any]] = []
    seen_edge_ids: set[str] = set()
    source_ids: set[str] = {origin.source_id}

    while queue and len(edges_out) < limit:
        curr_id, depth = queue.popleft()
        if depth >= max_depth:
            continue

        candidates = []
        if direction in {"outgoing", "both"}:
            candidates.extend(("outgoing", r) for r in store.relations_from.get(curr_id, []))
        if direction in {"incoming", "both"}:
            candidates.extend(("incoming", r) for r in store.relations_to.get(curr_id, []))

        for edge_dir, rel in candidates:
            if rel.id in seen_edge_ids:
                continue
            if wanted_types and rel.relation_type not in wanted_types:
                continue
            if official_only:
                src = store.source(rel.source_id)
                if not src or src.status != "official":
                    continue

            next_id = rel.to_entity_id if edge_dir == "outgoing" else rel.from_entity_id
            next_feat = store.feature(next_id)
            if next_feat is None:
                continue
            if official_only and not store.is_official_feature(next_feat):
                continue

            seen_edge_ids.add(rel.id)
            source_ids.add(rel.source_id)
            source_ids.add(next_feat.source_id)
            from_feat = store.feature(rel.from_entity_id)
            to_feat = store.feature(rel.to_entity_id)
            edges_out.append({
                "id": rel.id,
                "hop": depth + 1,
                "traversal_direction": edge_dir,
                "from_entity_id": rel.from_entity_id,
                "from_name": from_feat.name if from_feat else rel.from_entity_id,
                "from_layer": from_feat.layer if from_feat else None,
                "to_entity_id": rel.to_entity_id,
                "to_name": to_feat.name if to_feat else rel.to_entity_id,
                "to_layer": to_feat.layer if to_feat else None,
                "relation_type": rel.relation_type,
                "link_method": rel.link_method,
                "confidence": rel.confidence,
                "quantity": rel.quantity,
                "share_pct": rel.share_pct,
                "unit": rel.unit,
                "period": rel.period,
                "notes": rel.notes,
                "source_id": rel.source_id,
                "source_url": rel.source_url,
            })
            if len(edges_out) >= limit:
                break

            if next_id not in visited_entities:
                visited_entities[next_id] = depth + 1
                # Avoid expanding huge hub nodes like a whole marz beyond hop 1
                if next_feat.layer not in {"admin", "districts"} or depth == 0:
                    queue.append((next_id, depth + 1))

    connected_entities = []
    by_layer: dict[str, int] = {}
    for fid, hop in sorted(visited_entities.items(), key=lambda kv: (kv[1], kv[0])):
        if fid == entity_id:
            continue
        f = store.feature(fid)
        if f is None:
            continue
        by_layer[f.layer] = by_layer.get(f.layer, 0) + 1
        connected_entities.append({
            "id": f.id,
            "name": f.name,
            "name_hy": f.name_hy,
            "layer": f.layer,
            "kind": f.kind,
            "hop": hop,
            "status": f.status,
            "source_id": f.source_id,
            "source_url": f.source_url,
        })

    by_relation_type: dict[str, int] = {}
    for e in edges_out:
        rt = e["relation_type"]
        by_relation_type[rt] = by_relation_type.get(rt, 0) + 1

    return {
        "operation": "trace_entity_relations",
        "entity": {
            "id": origin.id,
            "name": origin.name,
            "name_hy": origin.name_hy,
            "layer": origin.layer,
            "source_id": origin.source_id,
            "source_url": origin.source_url,
        },
        "direction": direction,
        "max_depth": max_depth,
        "official_only": official_only,
        "edge_count": len(edges_out),
        "connected_entity_count": len(connected_entities),
        "by_relation_type": by_relation_type,
        "by_layer": by_layer,
        "connected_feature_ids": [c["id"] for c in connected_entities],
        "connected_entities": connected_entities,
        "edges": edges_out,
        "source_ids": sorted(source_ids),
        "caveats": [
            "Each relation carries its link_method (official_explicit, topological, spatial_contained, or spatial_proximity) and confidence.",
            "Topological/spatial connectivity shows physical or administrative linkage, not metered flow allocation unless an official quantity is explicitly recorded on the edge.",
        ],
    }
