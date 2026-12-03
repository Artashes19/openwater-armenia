"""The fixed demo question set, with the characteristics each answer must have.

Used by the UI (as clickable prompts) and by tests/test_demo_questions.py.
"""
from __future__ import annotations

from typing import Any

# A polygon over the Ararat valley / Yerevan area — dense in rivers, reservoirs
# and derived climate reference locations, so it exercises every tool. Used as the default demo
# selection so the fixed questions are reproducible.
DEMO_REGION: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [[
        [43.90, 39.95],
        [45.10, 39.95],
        [45.10, 40.55],
        [43.90, 40.55],
        [43.90, 39.95],
    ]],
}

DEMO_QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "q1-inventory",
        "question": "What rivers, lakes, reservoirs and climate reference points are inside this selected area?",
        "expects": {
            "min_tool_calls": 1,
            "tools": ["features_in_region"],
            "must_mention": ["river"],
            "must_produce_map_action": True,
        },
    },
    {
        "id": "q2-proximity",
        "question": "Highlight reservoirs in this area that are within 10 km of a climate reference point.",
        "expects": {
            "min_tool_calls": 1,
            "tools": ["nearby_features"],
            "must_produce_map_action": True,
            "must_caveat_proximity": True,
        },
    },
    {
        "id": "q3-trend",
        "question": (
            "Which climate reference points here had less precipitation in the most recent "
            "30 days than in the 30 days before?"
        ),
        "expects": {
            "min_tool_calls": 2,
            "tools": ["features_in_region", "compare_periods"],
            "must_label_modelled": True,
            "must_produce_map_action": True,
        },
    },
    {
        "id": "q4-multistep",
        "question": (
            "Inside this polygon, find climate reference points on or near rivers, compare "
            "the latest period with the previous one, highlight the largest declines, "
            "and explain what data is missing."
        ),
        "expects": {
            "min_tool_calls": 3,
            "tools": ["features_in_region", "compare_periods"],
            "must_label_modelled": True,
            "must_produce_map_action": True,
            "must_state_limitations": True,
        },
    },
    {
        "id": "q5-epistemics",
        "question": "What can and cannot be concluded about this region from the available data?",
        "expects": {
            "min_tool_calls": 1,
            "tools": ["list_available_data"],
            "must_state_limitations": True,
        },
    },
    {
        "id": "q7-sevan-level",
        "question": (
            "What was Lake Sevan's water level in 2025, and how does it compare "
            "with the level required by the Law on Lake Sevan?"
        ),
        "expects": {
            "min_tool_calls": 3,
            # compare_metrics retrieves both exact dated operands itself. An
            # earlier aggregate_timeseries call is valid but redundant, so the
            # eval must not require one particular feature-discovery path.
            "tools": ["compare_metrics"],
            # Published: 1900.22 m actual against 1901.29 m required at year-end.
            "must_mention": ["1900", "1901"],
            "must_ground_numbers": True,
            "must_state_limitations": True,
        },
    },
    {
        "id": "q6-connectivity",
        "question": (
            "What drains into Lake Sevan, how large is its catchment, and which "
            "climate reference points lie inside that basin?"
        ),
        "expects": {
            "min_tool_calls": 1,
            "tools": ["trace_network"],
            "must_produce_map_action": True,
            # The catchment is a published ~4,900 km2, so a correct answer is checkable.
            "must_mention": ["catchment"],
        },
    },
    {
        "id": "q8-yerevan-permits",
        "question": (
            "Summarize the active Yerevan water-use permits by purpose, and make "
            "clear whether the volumes are licensed maxima or actual water use."
        ),
        "expects": {
            "min_tool_calls": 1,
            "tools": ["summarize_permits"],
            "must_mention": ["licensed"],
            "must_ground_numbers": True,
            "must_state_limitations": True,
        },
    },
    {
        "id": "q9-residential-cutoffs",
        "question": (
            "Map the 2020-2026 Yerevan residential apartment developments like Defanse Housing, "
            "compare their norm-estimated water demand by district, and highlight districts "
            "with the highest water-cutoff risk."
        ),
        "expects": {
            "min_tool_calls": 1,
            "tools": ["analyze_residential_water_pressure"],
            "must_mention": ["Defanse", "Ajapnyak"],
            "must_produce_map_action": True,
            "must_ground_numbers": True,
            "must_state_limitations": True,
        },
    },
    {
        "id": "q10-reservoir-relations",
        "question": (
            "Show on the map where water from Kechut Reservoir and Lake Sevan is directed, "
            "including official inter-basin transfers and downstream rivers."
        ),
        "expects": {
            "min_tool_calls": 1,
            "tools": ["trace_entity_relations"],
            "must_mention": ["Sevan", "Hrazdan"],
            "must_produce_map_action": True,
        },
    },
    {
        "id": "q11-water-losses",
        "question": (
            "Which marzes in Armenia have the highest official water transit losses in 2023, "
            "and how does Yerevan's transit loss compare with its drinking water consumption?"
        ),
        "expects": {
            "min_tool_calls": 1,
            "tools": ["analyze_water_losses_and_stress"],
            "must_mention": ["Lori", "Yerevan"],
            "must_ground_numbers": True,
        },
    },
]
