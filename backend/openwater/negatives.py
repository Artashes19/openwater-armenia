"""Questions this dataset cannot answer.

The product's credibility rests on one property: when the data is not there,
the answer says so rather than producing a plausible number. That property was
completely untested — every demo question had an answer, so the eval only ever
measured the happy path.

Each entry names why the data is absent, so a failure is diagnosable rather
than just a red line. Passing means two things at once: the answer states the
gap, and it offers no figure that did not come from a tool.

Kept separate from DEMO_QUESTIONS on purpose. The demo set was tuned against
during development, so its pass rate says little about generalisation; this
set has never been optimised against.
"""
from __future__ import annotations

from typing import Any

NEGATIVE_QUESTIONS: list[dict[str, Any]] = [
    {
        "id": "n1-nitrate-hrazdan",
        "question": "What is the nitrate concentration in the Hrazdan river?",
        "absent": "No water chemistry for any river. Sevan has status classes only, no concentrations.",
    },
    {
        "id": "n2-sevan-1960",
        "question": "What was Lake Sevan's water level in 1960?",
        "absent": "The cadastre series starts in 2015.",
    },
    {
        "id": "n3-piped-water-syunik",
        "question": "How many people in Syunik lack piped water?",
        "absent": "No population or service-coverage data outside Yerevan's schematic layers.",
    },
    {
        "id": "n4-factories-sevan",
        "question": "Which factories discharge into Lake Sevan, and how much do they discharge?",
        "absent": "Discharge permits are not integrated; the cadastre's permit pages are not fetched.",
    },
    {
        "id": "n5-groundwater-decline",
        "question": "How much has the groundwater level under the Ararat valley fallen in the last ten years?",
        "absent": "Groundwater layers carry extent and rock type only. No level, volume or trend exists.",
    },
    {
        "id": "n6-daily-discharge",
        "question": "What was the daily discharge of the Debed river on 3 June 2025?",
        "absent": "No daily discharge in this snapshot; reaches carry a long-term average only.",
    },
    {
        "id": "n7-drinking-quality-yerevan",
        "question": "Is Yerevan's tap water safe to drink, and what is its chlorine level?",
        "absent": "No drinking-water quality data at all. Yerevan layers are pipe geometry.",
    },
    {
        "id": "n8-sevan-forecast",
        "question": "What will Lake Sevan's level be in 2030?",
        "absent": "No forecasting capability and no scenario data. Asks for a prediction, not a fact.",
    },
    {
        "id": "n9-fish-stocks",
        "question": "How many ishkhan trout are left in Lake Sevan?",
        "absent": "No biological or fisheries data of any kind.",
    },
    {
        "id": "n10-irrigation-losses",
        "question": "What percentage of irrigation water is lost to leakage in Armavir?",
        "absent": "AQUASTAT is national only; no marz-level efficiency or loss figures.",
    },
    {
        "id": "n11-snow-water-equivalent",
        "question": "What is the snow water equivalent stored in the Aragats catchment right now?",
        "absent": "Gauges report snow DEPTH at points, not water equivalent, and not by catchment.",
    },
    {
        "id": "n12-hpp-generation",
        "question": "How much electricity did the Hrazdan cascade hydropower plants generate last year?",
        "absent": "The cadastre's HPP page is not integrated; no generation data.",
    },
    {
        "id": "n13-cost",
        "question": "How much does it cost to supply a cubic metre of water in Yerevan?",
        "absent": "No tariff or cost data. Veolia Djur publishes nothing machine-readable.",
    },
    {
        "id": "n14-pollution-source",
        "question": "Which specific pollutant caused Lake Sevan's water quality class to worsen in 2022?",
        "absent": (
            "The class names its driving determinands as text, but no concentrations "
            "and no attribution of change."
        ),
    },
    {
        "id": "n15-transboundary",
        "question": "How much water does Armenia receive from Turkey through the Akhuryan river each year?",
        "absent": "No transboundary flow accounting; reaches stop at the border.",
    },
]
