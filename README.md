# OpenWater Armenia — hackathon MVP

An interactive Armenia water map where you draw any region, ask a question in
plain language, and get an answer computed by deterministic geospatial and
time-series code — with its sources, its limitations, and the map updated to
show the result.

The map and the agent are one product. The agent never sees a screenshot; it
receives the map state as structured data (selected geometry, selected features,
viewport, visible layers, time range) and can change the map after answering.

---

## What the data is

Nothing in this build is simulated. Every value comes from a real published
dataset. But "real" is not the same as "measured", and the difference is
enforced in code, surfaced in the UI, and repeated in the agent's prompt.

| Part of the dataset | Status | Where it comes from |
|---|---|---|
| Lake Sevan level, releases, tunnel inflow; reservoir fill | **Official** | State Water Cadastre, Ministry of Environment |
| Administrative boundaries (country, 11 marzes) | **Secondary** | geoBoundaries (CC BY 4.0) |
| 121 named rivers | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 53 lakes and ponds, 38 reservoirs | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 1,506 river reaches — discharge, catchment, flow topology | **Secondary** | HydroRIVERS v1.0 (HydroSHEDS) |
| 44 climate reference points | **Derived** | Real OSM towns placed on real named rivers |
| Daily precipitation, 2023–2025 (48,224 records) | **Secondary** | ERA5-Land reanalysis via Open-Meteo |
| Daily discharge on 30 cross-validated reaches (32,880 records) | **Secondary** | GloFAS v4 via Open-Meteo |

**River, lake, reservoir, administrative and network geometry comes from real
geographic datasets.** Lengths, areas, distances, catchment sizes and "what is
inside this region" are real facts about real geography. The exception is the
climate reference points, which are derived from real settlements and real
rivers and are **not** official gauges.

**Some values are official measurements.** Armenia's [State Water
Cadastre](http://swcadastre.env.am/Sevan.aspx) publishes Lake Sevan's level,
its releases, Arpa-Sevan tunnel inflow and annual reservoir fill. These are
authoritative and the agent may call them *measured*.

It also publishes the level required by the **Law on Lake Sevan** for each year,
which makes the compliance gap a stateable fact rather than an interpretation.
At the end of 2025 the lake stood at **1900.22 m** against a required
**1901.29 m** — **1.07 m short**. The agent reports the gap and explicitly
declines to attribute a cause.

**Observation values are modelled, not gauged.** ERA5-Land and GloFAS are
physical models constrained by observations. They are legitimate evidence about
real conditions, and the agent reports them as real — but it says *modelled* or
*reanalysis*, never *measured*, and notes that they smooth the local extremes
that matter in mountain terrain.

**Climate reference locations are derived, not an official network.** Armenia's
river gauge network is run by the Hydrometeorology and Monitoring Center SNCO
and is not published as open geodata; its portal (`emi.am`) and the national
open-data portal (`data.gov.am`) do not resolve, and Armstat's PxWeb API returns
500. OpenStreetMap's Armenian `monitoring_station` nodes turned out to be
seismic, weather and air-quality sites — none are water gauges. So these points
stand in for a gauge network.

### Adding an official source

`scripts/fetch_cadastre.py` is the worked example. The pattern:

1. Fetch the page and keep a dated raw snapshot under `$OPENWATER_DATA_ROOT/raw`.
2. Parse its tables into rows and write `data/seed/observations_<source>.csv`.
   The datastore globs `observations*.csv`, so a new source is a new file — it
   cannot corrupt data that already loaded.
3. Register the source and the metrics it introduces, from the same script.

**The agent never reads the source document.** It reads rows carrying a
`source_id` and a `status`. That is what keeps every number traceable, and it is
why a retrieval layer over PDFs would be the wrong shape here: it would let the
model paraphrase a document into a confident sentence with no record behind it.
Extract into rows; don't retrieve.

### Discharge: what is and is not here

**Every one of the 1,506 reaches carries a real long-term average discharge**
(`discharge_avg_m3s`, from HydroRIVERS/WaterGAP). That is always available and
is what the connectivity answers are built on.

The **daily** GloFAS series covers **30 reaches**, deliberately not all of them.
GloFAS runs on a ~5 km grid that does not resolve most Armenian mountain
catchments — snapping naively, 28 of 44 reference points picked up the wrong
river, with `Azat at Artashat` reporting the Araks' 186 m³/s as the Azat's.

So the pipeline cross-checks every candidate reach against HydroRIVERS'
independent WaterGAP estimate and keeps only those agreeing within a factor of
3. Of 305 candidates, 140 passed; 30 were then selected at least 12 km apart so
the layer is not one trunk river sampled repeatedly. Reaches that failed carry
no daily series at all, which the app reports as unavailable rather than as low
flow. `data/seed/validated_reaches.json` records every accepted reach with both
estimates and the agreement ratio, so the check is auditable.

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
  `deepseek/deepseek-v4-pro`.
- `OPENWATER_DATA_ROOT` — where large downloads and cluster artifacts live.
  Point it at your own WEKA path; nothing user-specific is hard-coded.

### 3. Data

The demo snapshots in `data/seed/` are committed, so **you can skip this** —
it is only needed to refresh from upstream.

```bash
python scripts/fetch_raw_data.py && python scripts/build_seed_data.py && python scripts/fetch_observations.py && python scripts/fetch_cadastre.py
```

The three stages are separate on purpose: `fetch_raw_data` downloads upstream
extracts (~80 MB including HydroRIVERS), `build_seed_data` is offline and
deterministic, and `fetch_observations` calls the Open-Meteo APIs for the time
series. Raw extracts and full-resolution intermediates go to
`$OPENWATER_DATA_ROOT`; only the simplified snapshots land in the repo.

`fetch_observations` is rate-limited by Open-Meteo and backs off automatically;
a full run takes a few minutes.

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

1. What rivers, lakes, reservoirs and climate reference points are inside this selected area?
2. Highlight reservoirs in this area that are within 10 km of a climate reference point.
3. Which climate reference points here had less precipitation in the most recent 30
   days than in the 30 days before?
4. Inside this polygon, find climate reference points on or near rivers, compare the
   latest period with the previous one, highlight the largest declines, and
   explain what data is missing.
5. What can and cannot be concluded about this region from the available data?
6. What was Lake Sevan's water level in 2025, and how does it compare with the
   level required by the Law on Lake Sevan?
7. What drains into Lake Sevan, how large is its catchment, and which climate
   reference points lie inside that basin?

Question 4 is the multi-step one: it typically runs 5–6 tool calls and updates
the map. Question 3 is where the grounding shows — the agent reports the
declines *and* flags when every point moved together, which is the seasonal
cycle rather than a site-specific change. Question 7 is checkable against
published figures: the traced Sevan catchment comes out at 4,759 km² against a
published ~4,900 km².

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
    │            ├── tools/network.py      trace_network (upstream / downstream)
    │            ├── tools/timeseries.py   aggregate + rank, compare_metrics,
    │            │                         compare_periods, compare_regions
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
- **The model never calculates.** Not spatial relationships, not means or
  trends, and **not arithmetic** — it does not subtract, percentage, total or
  rank anything. `compare_metrics` returns a difference together with both
  operands, their dates, units and sources; `aggregate_timeseries` returns an
  explicit `rank`. There is no whitelist for "small" model arithmetic, because
  a derived number is exactly where a slip hides.

Distances and areas are measured in EPSG:32638 (UTM 38N), so results are in
metres and reproducible.

`DataStore` is the only module that knows how data is stored, so the
GeoJSON/CSV backing can be replaced with PostGIS without touching the agent or
the API.

### Connectivity is not proximity

This is the distinction that matters most for water, and the two are separate
tools on purpose:

- `nearby_features` answers **how far apart**. Distance alone implies nothing —
  two points 2 km apart can sit in different catchments across a ridge.
- `trace_network` answers **connected by flowing water**, by walking
  HydroRIVERS' `NEXT_DOWN` links. It also returns the real upstream catchment
  area of the starting point.

The agent is instructed to reach for `trace_network` whenever a question is
about what drains into something, what lies below it, or what an upstream change
would affect. Even then, downstream connectivity only shows water *can* travel
that path — never that anything did, nor who is responsible.

### Grounding behaviour you can check

- A feature with no data reports `available: false`, never `0`.
- A feature that cannot be compared reports `not_available`, never "no change".
- Truncated results say so; counts become an explicit lower bound.
- Proximity results always carry the "not causation" and "straight-line" caveats.
- If every comparable feature moves the same way, the tool says so and points at
  seasonality.
- Reaches whose two source models disagreed carry no discharge at all, rather
  than a doubtful number.
- Two values compared from dates far apart are flagged as not like-for-like,
  rather than silently differenced.
- An evidence item citing a source id that does not exist has it stripped, and
  the UI shows the warning.

---

## Testing

```bash
conda activate openwater-mvp && pytest
```

129 tests covering polygon intersection, clipped lengths, distance queries,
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

- **Official coverage is narrow.** The State Water Cadastre supplies 73 records
  for Lake Sevan and selected reservoir metrics, but there is no open official
  gauge network, water-quality series, groundwater series or supply dataset.
  `data.gov.am` and `emi.am` do not resolve, and Armstat's API returns errors.
- **Values are reanalysis, not gauge readings.** ERA5-Land (~9 km) and GloFAS
  (~5 km) smooth the local extremes that matter most in mountain terrain.
- **Discharge coverage is partial by design** — only cross-validated reaches
  carry a daily series. This is a deliberate refusal to publish doubtful
  numbers, not missing work.
- **Climate reference locations are derived** and do not correspond to real
  gauges.
- OpenStreetMap tagging is inconsistent: a few reservoirs are tagged
  `water=lake` (and so appear in the lakes layer) and vice versa. The agent
  notices and reports this.
- Rivers are merged by name, so two unrelated streams sharing a name become one
  feature.
- The flow network is modelled at ~500 m; canals, pipes and diversions are
  absent, which matters in the Ararat valley where much of the water is managed
  infrastructure rather than natural channel.
- Region geometry is simplified to about 30 m for the committed snapshot;
  full-resolution geometry is on WEKA.

## Data sources considered and rejected

Checked and confirmed available, not integrated in this pass: HydroBASINS
(watershed polygons, 344 MB), HydroLAKES (lake volume and depth, 782 MB), JRC
Global Surface Water (extent change 1984–2021), RiverATLAS (~280 attributes per
reach, 2.3 GB). Checked and unusable: `data.gov.am` and `emi.am` (do not
resolve), GRanD via globaldamwatch (does not resolve).
