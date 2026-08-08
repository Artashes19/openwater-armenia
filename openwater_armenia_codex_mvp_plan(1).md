# OpenWater Armenia - Hackathon MVP Plan for Codex

## Goal

Build one reliable end-to-end demo:

- an interactive Armenia water map;
- a small set of real public water-data layers;
- arbitrary region selection on the map;
- a DeepSeek agent that answers questions about the selected map context;
- deterministic geospatial and time-series tools behind the agent;
- source-aware answers that can highlight or add results to the map.

The map and agent are one product. The agent must understand the selected region, visible layers, selected features, filters, and time range. It must also be able to change the map after answering.

Do not build a comprehensive national platform during the hackathon. Build the smallest useful data foundation that proves this interaction.

## Core Demo Flow

1. The user opens the Armenia water map.
2. The user turns layers on or off.
3. The user draws a polygon, rectangle, or circle, or uses the current viewport.
4. The user asks a natural-language question.
5. The agent receives the map state as structured data, not as a screenshot.
6. The agent calls deterministic backend tools.
7. The app shows:
   - a concise answer;
   - evidence and source links;
   - limitations and missing data;
   - highlighted features, a result layer, or a chart on the map.

Region priority:

1. drawn region;
2. selected feature;
3. current viewport;
4. all of Armenia.

## MVP Data Scope

Use only the data needed for the demo.

Required layers:

- Armenia and administrative boundaries;
- rivers;
- lakes and reservoirs;
- monitoring stations or observation locations;
- at least one historical metric that supports trend comparison.

Prefer real public data. If a useful time series is unavailable, create a small simulated dataset and label every simulated record clearly.

Use local data snapshots during the demo. The main experience must not depend on live external APIs.

Keep a minimal source catalog containing:

- source name;
- organization;
- original URL;
- retrieval date;
- official, secondary, derived, or simulated status.

Every feature and observation must reference a source.

## Minimal Data Model

Keep only three core concepts:

- `Feature`: river, lake, reservoir, station, or administrative area with geometry and names;
- `Observation`: metric, timestamp, value, unit, and related feature;
- `Source`: provenance and status.

Do not build a complete water ontology, knowledge graph, or exhaustive dataset registry.

Compute spatial relationships when queried instead of modeling all relationships in advance.

## Interactive Map Requirements

The main page should contain:

- map;
- layer controls;
- drawing and selection controls;
- compact chat/investigation panel;
- result and source panel.

Required interactions:

- toggle layers;
- click a feature for details;
- draw and clear an arbitrary region;
- select a time range where supported;
- display the active region clearly;
- highlight agent results;
- add a temporary result layer;
- open a relevant chart or feature panel.

Do not spend time on multiple pages, account systems, or a large public-portal design.

## Map Agent

Use one DeepSeek agent with function calling.

For every question, pass a compact map context containing:

- selected geometry;
- selected feature IDs;
- current viewport bounds;
- visible layers;
- active filters;
- active time range.

The agent should use visible layers as the default scope. It may use another available layer when necessary, but it must state that it did so and make that layer visible in the result.

The agent must not execute arbitrary SQL or estimate spatial relationships itself. It chooses semantic operations; deterministic code performs the calculations.

Implement a small tool set covering:

- features inside a region;
- nearby features within a radius;
- feature details and source metadata;
- time-series aggregation and trend calculation;
- comparison of two periods or two selected regions.

Tool results must include record IDs and source IDs.

The final agent response should contain:

- answer;
- evidence;
- limitations;
- short list of operations performed;
- map actions.

Supported map actions should include:

- highlight features;
- fit map bounds;
- show or hide a layer;
- add a result GeoJSON layer;
- open a feature or chart.

Do not expose hidden chain-of-thought. Show only a short operation trace such as: "Queried 12 stations, compared two 30-day periods, and highlighted 3 declines."

## Questions the Demo Must Handle

At minimum:

1. "What rivers, lakes, reservoirs, and stations are inside this selected area?"
2. "Highlight reservoirs in this area that are within 10 km of a monitoring station."
3. "Which stations here declined in the latest period compared with the previous period?"
4. "Inside this polygon, find stations on or near rivers, compare the latest period with the previous one, highlight the largest declines, and explain what data is missing."
5. "What can and cannot be concluded about this region from the available data?"

At least one demo question must require multiple tool calls and must visibly update the map.

## Grounding Rules

- Never invent missing measurements.
- Show "Not available" instead of zero.
- Label simulated and derived values.
- Keep source URLs and retrieval dates.
- Do not present proximity as proof of responsibility or causation.
- State when the data is insufficient.
- Keep calculations deterministic and reproducible.

## Explicitly Out of Scope

Do not implement now:

- crowdsourced reports or public troubleshooting submissions;
- water abstraction permits;
- companies or industrial facilities;
- authentication, moderation, or notifications;
- RAG, embeddings, or vector databases;
- multi-agent systems;
- full automated ingestion infrastructure;
- exhaustive data discovery and documentation;
- production-scale database or deployment work.

Water abstraction permits and company layers are the next extension after the base map-agent flow works. Crowdsourcing comes later.

## Technical Direction

First inspect and reuse the existing repository. Do not replace working architecture unnecessarily.

If the project is greenfield, use a simple web stack with MapLibre and TypeScript. For the MVP, local GeoJSON/JSON/CSV plus a reliable geospatial library is acceptable.

Use PostGIS only if it already exists or can be added without delaying the vertical slice. Keep the analysis tools behind a service interface so the storage layer can be replaced later.

Keep the DeepSeek integration in one service and read the API key from `DEEPSEEK_API_KEY`.

### Compute and Data Environment

- Create a dedicated Conda environment for this project, for example `openwater-armenia`. Commit an `environment.yml` or equivalent reproducible environment file. Do not install project Python dependencies into the base environment.
- Use the WEKA shared filesystem for downloading/installing datasets and for storing processed data, caches, intermediate artifacts, model outputs, and checkpoints. Keep only small demo-ready snapshots in the repository. Make the data root configurable, for example through `OPENWATER_DATA_ROOT`, and do not hard-code a user-specific WEKA path.
- SLURM is available for cluster CPU and GPU workloads. Use it when beneficial for dataset preprocessing, geospatial conversion, simulations, batch evaluation, or model-heavy jobs. Provide small reusable `sbatch` scripts under `scripts/slurm/` for any such workloads.
- Use CPU jobs by default and request GPUs only for workloads that can actually benefit from them. Record job logs and write persistent outputs to WEKA.
- The interactive web demo must not depend on a live SLURM job. Precompute cluster-generated artifacts and expose them to the application through local snapshots or backend-readable files.
- Keep partition names, account names, resource limits, and cluster paths configurable rather than embedding site-specific values in application code.

## Implementation Order

1. Inspect and run the repository. Write only a short implementation note; do not stop at planning.
2. Create the dedicated Conda environment and verify the available WEKA and SLURM setup without blocking local development.
3. Load the minimum map layers and source metadata, storing larger datasets and processing artifacts on WEKA.
4. Build layer controls, feature details, and arbitrary region selection.
5. Implement deterministic region, distance, and time-series analysis functions. Use SLURM for expensive batch preprocessing or evaluation when useful.
6. Pass structured map context to DeepSeek and expose the functions as tools.
7. Apply the agent's map actions and show evidence, sources, and limitations.
8. Add the fixed demo questions, error states, and a small validation suite.

## Validation

Add lightweight tests for:

- polygon intersection;
- distance queries;
- period aggregation and comparison;
- missing-data behavior;
- source IDs on evidence;
- valid map actions.

Create a small fixed set of demo questions with expected result characteristics. The goal is a reliable end-to-end map-grounded agent, not broad chatbot coverage.

## Definition of Done

The MVP is complete when a user can:

1. open an interactive Armenia water map;
2. toggle the implemented layers;
3. draw any region;
4. ask a question without manually describing coordinates;
5. receive an answer grounded in deterministic tool results;
6. see relevant features or derived results on the map;
7. inspect the sources and operations used;
8. see explicit data limitations and simulated-data labels;
9. complete one multi-step spatial and temporal investigation.

Deliver:

- working application;
- local seed datasets and source catalog;
- deterministic analysis tools;
- DeepSeek map-agent integration;
- concise README with setup and demo questions;
- reproducible Conda environment specification;
- documented WEKA data-root configuration and any SLURM job scripts used.
