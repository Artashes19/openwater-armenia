# OpenWater Armenia — hackathon MVP

An interactive Armenia water map where you draw any region, ask a question in
plain language, and get an answer computed by deterministic geospatial and
time-series code — with its sources, its limitations, and the map updated to
show the result.

The map and the agent are one product. The agent never sees a screenshot; it
receives the map state as structured data (selected geometry, selected features,
viewport, visible layers, time range) and can change the map after answering.

---

## What is real and what is not

This distinction is enforced in the code, surfaced in the UI, and repeated in
the agent's system prompt. Read it before demoing.

| Part of the dataset | Status | Where it comes from |
|---|---|---|
| Administrative boundaries (country, 11 marzes) | **Secondary** | geoBoundaries (CC BY 4.0) |
| 121 named rivers | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 53 lakes and ponds, 38 reservoirs | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 44 observation points | **Derived** | Real OSM towns snapped onto real named rivers |
| 19,520 discharge / water-level records | **Simulated** | Seeded synthetic model — **no real information** |

All geometry is real. Lengths, areas, distances and "what is inside this region"
are real facts about real geography.

**Station positions are derived, not an official network.** Armenia's water
monitoring is run by the Hydrometeorology and Monitoring Center SNCO under the
Ministry of Environment, and is not published as open geodata. OpenStreetMap's
Armenian `monitoring_station` nodes turned out to be seismic, weather and air
quality — none are water gauges — so the observation points here stand in for a
gauge network so the spatial workflow can be demonstrated.

**Every observation value is simulated.** They are generated from a seeded
seasonal snowmelt model. They reproduce the *shape* of an Armenian river regime
and nothing else. Never cite them as measurements.

Replacing the simulated series with real data is a drop-in change: write real
rows into `data/seed/observations.csv` with a source whose status is `official`,
and the labelling throughout the stack follows automatically.

---

## Setup

### 1. Environment

```bash
conda env create -f environment.yml
```

```bash
conda activate openwater-mvp && pip install -e . --no-deps
```

### 2. Configuration

```bash
cp .env.example .env
```

Then edit `.env`:

- `DEEPSEEK_API_KEY` — required for the agent. The map, layers, feature details
  and charts all work without it.
- `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` — native DeepSeek
  (`https://api.deepseek.com/v1` + `deepseek-chat`) or any OpenAI-compatible
  gateway. Verified working through OpenRouter with
  `deepseek/deepseek-v4-flash`.
- `OPENWATER_DATA_ROOT` — where large downloads and cluster artifacts live.
  Point it at your own WEKA path; nothing user-specific is hard-coded.

### 3. Data

The demo snapshots in `data/seed/` are committed, so **you can skip this** —
it is only needed to refresh from upstream.

```bash
python scripts/fetch_raw_data.py && python scripts/build_seed_data.py
```

Raw extracts (~13 MB) and full-resolution intermediates go to
`$OPENWATER_DATA_ROOT`; only the simplified snapshots land in the repo.

### 4. Run

Backend:

```bash
conda activate openwater-mvp && uvicorn openwater.main:app --reload --port 8000
```

Frontend, in a second shell:

```bash
cd frontend && npm install && npm run dev
```

Open <http://localhost:5173>. The dev server proxies `/api` to port 8000.

For a single-process demo, build the frontend once (`cd frontend && npm run
build`) and FastAPI will serve it from `/`.

---

## Using it

1. Toggle layers in the left sidebar.
2. Draw a region — **Polygon** (click, double-click to close), **Rectangle**
   (drag), **Circle** (drag from centre), or **Use current view**.
3. Ask a question on the right, or pick one from **Demo questions**.
4. Read the answer, its evidence, its limitations, the operations that were run,
   and the sources. The map highlights results and zooms to them.

Click any feature for its attributes, provenance and time series. Missing values
appear as gaps in the chart — never as zero.

The basemap is off by default: the default style is fully self-contained, so the
demo does not depend on any live external service. Turn on **Street basemap** if
you have internet and want streets underneath.

### Region priority

When you ask a question the analysis region is chosen in this order: drawn
region → selected feature → current viewport → all of Armenia. The active choice
is always shown in the sidebar and echoed back in the answer.

### Demo questions

1. What rivers, lakes, reservoirs and stations are inside this selected area?
2. Highlight reservoirs in this area that are within 10 km of a monitoring station.
3. Which stations here declined in the latest period compared with the previous period?
4. Inside this polygon, find stations on or near rivers, compare the latest
   period with the previous one, highlight the largest declines, and explain what
   data is missing.
5. What can and cannot be concluded about this region from the available data?

Question 4 is the multi-step one: it typically runs 5–6 tool calls and updates
the map. Question 3 is where the grounding shows — the agent reports the
declines *and* flags that every station moved together, which is the seasonal
cycle rather than a site-specific change.

---

## How it works

```
frontend (MapLibre + TypeScript)
    │  map state: geometry, selected ids, viewport, visible layers, time range
    ▼
POST /api/ask
    │
    ▼
agent.py ── one DeepSeek conversation, function calling
    │            │
    │            ├── tools/spatial.py      features_in_region, nearby_features, feature_details
    │            ├── tools/timeseries.py   aggregate, compare_periods, compare_regions
    │            └── tools/registry.py     schemas, dispatch, operation trace
    │
    ▼
mapactions.py ── validates every requested map change against real feature ids
    │
    ▼
answer + evidence + limitations + operations + map actions
```

Two rules are enforced in code rather than trusted to the model:

- **The model never supplies geometry.** It names `"current"` or an existing
  feature id; the dispatcher resolves that to real geometry. A result layer is
  assembled by the backend from feature ids, so the model cannot draw shapes
  onto the map that are not backed by real features.
- **The model never calculates.** It chooses which deterministic function to
  run. All spatial relationships, means, trends and comparisons are computed in
  Python and returned with record ids and source ids.

Distances and areas are measured in EPSG:32638 (UTM 38N), so results are in
metres and reproducible.

`DataStore` is the only module that knows how data is stored, so the
GeoJSON/CSV backing can be replaced with PostGIS without touching the agent or
the API.

### Grounding behaviour you can check

- A feature with no data reports `available: false`, never `0`.
- A feature that cannot be compared reports `not_available`, never "no change".
- Truncated results say so; counts become an explicit lower bound.
- Proximity results always carry the "not causation" and "straight-line" caveats.
- If every comparable feature moves the same way, the tool says so and points at
  seasonality.
- An evidence item citing a source id that does not exist has it stripped, and
  the UI shows the warning.

---

## Testing

```bash
conda activate openwater-mvp && pytest
```

78 tests covering polygon intersection, clipped lengths, distance queries,
period aggregation and comparison, missing-data behaviour, region priority, tool
dispatch, source ids on evidence, and map-action validation.

The end-to-end demo questions call the real model, so they are opt-in:

```bash
OPENWATER_LIVE_AGENT=1 pytest tests/test_demo_questions.py -v
```

To measure how reliably the agent meets the demo expectations across repeats:

```bash
python scripts/evaluate_demo_questions.py --repeats 3 --output demo-eval.json
```

### UI smoke check

A headless check that the built app actually boots — the map style loads, the
layer toggles and draw controls appear, the demo questions populate, and the
console stays clean. It needs Playwright's chromium (`npx playwright install
chromium`), which is optional and only used here.

```bash
cd frontend && npm run verify:ui
```

Add `AGENT=1` to also click a demo question and assert the answer, evidence,
limitations, operations and sources all render:

```bash
cd frontend && AGENT=1 npm run verify:ui
```

---

## WEKA and SLURM

`OPENWATER_DATA_ROOT` is the single knob for data placement. Under it:

- `raw/` — upstream downloads
- `work/` — full-resolution intermediates
- `outputs/` — evaluation results and cluster artifacts

Only the small demo snapshots live in the repository, under `data/seed/`.

Two batch jobs are provided. Partition, account, conda env and data root are all
read from the environment rather than hard-coded:

```bash
sbatch scripts/slurm/preprocess_data.sbatch
```

```bash
sbatch --export=ALL,OPENWATER_EVAL_REPEATS=5 scripts/slurm/evaluate_agent.sbatch
```

Both are CPU jobs — nothing here benefits from a GPU. **The web demo never waits
on a SLURM job**; it reads the snapshots these jobs produce.

---

## Deliberately out of scope

Not implemented, per the MVP plan: crowdsourced reports, abstraction permits,
company or industrial facility layers, authentication, RAG or vector search,
multi-agent systems, automated ingestion infrastructure, and production
deployment. Permits and company layers are the intended next extension once the
base map-agent flow is solid.

## Known limitations

- Observation values are simulated; no conclusion about real Armenian water
  conditions can be drawn from this build.
- Station positions are derived and do not correspond to real gauges.
- OpenStreetMap tagging is inconsistent: a few reservoirs are tagged
  `water=lake` (and so appear in the lakes layer) and vice versa. The agent
  notices and reports this.
- Rivers are merged by name, so two unrelated streams sharing a name become one
  feature.
- Region geometry is simplified to about 30 m for the committed snapshot;
  full-resolution geometry is on WEKA.
