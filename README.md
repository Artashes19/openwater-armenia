# OpenWater Armenia — Production Water Intelligence Platform

An interactive, PostgreSQL/PostGIS-backed Armenia water intelligence platform and
bilingual (`EN` / `Հայ`) map where citizens, researchers, and policymakers can
inspect traceable water resources, expose >50% water transit losses, analyze
2020–2026 Yerevan multi-apartment construction demand (including Defanse Housing)
against Veolia Djur cutoff-risk zones, traverse explicit hydro/infrastructure
relations, and query the database through a deterministically grounded LLM agent.

### Production Upgrades (PostGIS + Urban Pressure + Relations Graph)
- **PostgreSQL 16 + PostGIS 3.5** normalized spatial database (`sources`, `metrics`,
  `entities`, `observations`, `permits`, `residential_developments`, `entity_relations`)
  with foreign keys, GIST spatial indexes, and MVT vector tile serving
  (`/api/tiles/{layer}/{z}/{x}/{y}.pbf`).
- **Strict Tiered Trust Model & View-Only Gating:** Global **"Official sources only"**
  filter across map, search, observations, relations, export, and LLM chat.
  Yerevan Municipality GIS layers carry `redistributable=false` (view-only, HTTP 403
  on bulk export) while open layers support CSV & GeoJSON downloads.
- **2020–2026 Residential Permits & Cutoff Hotspots:** 56 verified Yerevan & Greater
  Yerevan multi-apartment developments led by **Defanse Housing (Ajapnyak, 140 ha,
  108 buildings, ~45,000 planned residents, 3.29 mln m³/yr SNiP norm)**, **Millennium
  Park (Malatia-Sebastia, ~2,800 apartments)**, **Bedeck Shengavit / Davtashen /
  Nor Nork / Erebuni / Abovyan**, **Skyline EVN**, **Artlife Kempinski**, **Almast
  Residence**, and **Amanoo Nork-Marash** (`7.12 mln m³/yr` total SNiP 2.04.02-84
  norm estimate) mapped alongside official **Armstat 2023 marz & 2024–2025 national**
  transit losses and Veolia Djur / RA Water Committee cutoff-risk profiles.
- **Entity Relations Graph (`entity_relations`):** 3,231 typed directed links
  (`flows_into`, `transfers_to` including Arpa–Sevan tunnel from Kechut Reservoir,
  `feeds`, `irrigates`, `supplies_drinking_water` mapping Aparan/Garni/Katnaghbyur/Arzakan
  trunk sources to all 12 Yerevan districts, `drains_to`, `located_in`,
  `nearby_supply_infrastructure`).
- **Government Decision-Support Console:** Interactive **National & Marz Water Ledger**
  (with adjustable target-loss rehabilitation recovery calculator & CSV export),
  **Pre-Permit Water Impact Checker** (`/api/simulate/permit-impact` + LLM tool
  `simulate_new_permit_impact`), and 1-click **Regulatory Entity Dossiers**
  (`/api/features/{id}/dossier`).
- **Two-Part Grounded LLM Chat:** Supports both OpenAI-compatible endpoints and
  native Google Gemini `generateContent` with strict verified-claim checking plus a
  clearly separated **`Analysis & Hypotheses`** block for investigative synthesis.
- **One-Command Deployment:** `docker-compose.yml` (PostGIS 16-3.5 + FastAPI + built
  React/TypeScript/MapLibre UI) plus native `scripts/ingest_postgis.py` and
  `scripts/fetch_production_sources.py`.

---

## What the data is

Nothing in this build is simulated. Every value comes from a real published
dataset. But "real" is not the same as "measured", and the difference is
enforced in code, surfaced in the UI, and repeated in the agent's prompt.

| Part of the dataset | Status | Where it comes from |
|---|---|---|
| Lake Sevan level, releases, tunnel inflow; reservoir fill | **Official** | State Water Cadastre, Ministry of Environment |
| Lake Sevan water-quality status classes, 2022–23 (379 records) | **Official** | Ministry of Environment via Open Data Armenia |
| Yerevan water supply, sewerage, storm drains, 12 districts | **Official** | Yerevan Municipality GIS |
| National water withdrawal, water stress, 1992–2020 | **Official** / estimated / imputed | FAO AQUASTAT |
| Per-marz reported water abstraction, consumption, losses and use, 2019–2023 (339 rows) | **Official** | Statistical Committee of Armenia |
| 79 Yerevan water-use permit rows (67 permit numbers) | **Official** | State Water Cadastre, Ministry of Environment |
| 12 candidate locations for named permit holders (covering 14 rows) | **Secondary** | OpenStreetMap via Nominatim (ODbL) |
| Administrative boundaries (country, 11 marzes) | **Secondary** | geoBoundaries (CC BY 4.0) |
| 121 named rivers | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 53 lakes and ponds, 38 reservoirs | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 1,068 Armenian settlements | **Secondary** | OpenStreetMap via Overpass (ODbL) |
| 1,506 river reaches — discharge, catchment, flow topology | **Secondary** | HydroRIVERS v1.0 (HydroSHEDS) |
| 53 weather stations, measured temperature, snow, rain (157k records) | **Secondary**, *gauged* | NOAA GHCN-Daily (public domain) |
| Rainfall vs 1981– baseline, per marz (27.5k records) | **Secondary** | CHIRPS via HDX (CC BY 4.0) |
| 260 aquifer and groundwater-zone polygons | **Secondary** | UNEP/GRID-Geneva & REC Caucasus GeoNode |
| 892 Yerevan public drinking fountains | **Secondary** | Acopian Center, AUA |
| 44 climate reference points | **Derived** | Real OSM towns placed on real named rivers |
| Daily precipitation, 2023–2025 (48,224 records) | **Secondary** | ERA5-Land reanalysis via Open-Meteo |
| Daily discharge on 30 cross-validated reaches (32,880 records) | **Secondary** | GloFAS v4 via Open-Meteo |

### Measured, modelled, or neither

Three words are kept apart everywhere in this project, because blurring them is
how a map turns into a lie:

- **Measured** — someone took a reading. The `gauges` layer contains NOAA GHCN
  meteorological stations, while the cadastre carries official Sevan water
  observations. These may be called *measured*, but the weather stations are
  not river-flow or water-level gauges.
- **Modelled or gridded estimate** — ERA5-Land, GloFAS and CHIRPS. Published
  estimates informed by observations, reported as real, but never called
  *measured*.
- **Derived** — the `stations` layer's positions, computed by this project.

The `gauges` and `stations` layers are deliberately separate, with separate
feature kinds, so nothing can quietly present one as the other. `stations` are
places we decided to sample a model; `gauges` are places with an instrument.

**Rainfall now has a baseline.** The `precip_*_normal_mm` metrics are the
1981-present long-term average and `precip_*_anomaly_pct` is rainfall as a
percentage of it. That is what lets the agent say a dry spell is *unusual*
rather than merely dry — and it does not have to compute the baseline itself,
which is the kind of arithmetic that should never be left to a model.

**What the new data still cannot say.** Groundwater has extent but no level,
volume or trend — nothing here shows whether an aquifer is declining. Yerevan's
utility layers are general-plan schematics, not an asset register, so counts
describe the plan and not every pipe. AQUASTAT figures are national and cannot
be apportioned to a marz. Water quality exists for Lake Sevan alone, for
fourteen months, as an ordinal class with no laboratory numbers behind it.

**Published geometry is real.** Lengths, areas, distances, catchment sizes and
"what is inside this region" are facts about the supplied geographic sources.
The climate reference point positions are the exception: they are derived from
real settlements and rivers and are not an official monitoring network.

**Some values are official measurements.** Armenia's [State Water
Cadastre](http://swcadastre.env.am/Sevan.aspx) publishes Lake Sevan's level,
its releases, Arpa-Sevan tunnel inflow and annual reservoir fill. These are
authoritative and the agent may call them *measured*.

It also publishes the level required by the **Law on Lake Sevan** for each year,
which makes the compliance gap a stateable fact rather than an interpretation.
At the end of 2025 the lake stood at **1900.22 m** against a required
**1901.29 m** — **1.07 m short**. The agent reports the gap and explicitly
declines to attribute a cause.

**Permits are legal records, not observations.** The cadastre's [water intake
and discharge register](http://swcadastre.env.am/WaterIntakeDischarge.aspx) is
scraped into 79 rows whose abstraction-location text explicitly identifies
Yerevan. It includes holders, permit numbers, validity dates, resources,
purposes and licensed abstraction/discharge maxima. Those quantities describe
what is permitted—not what was actually withdrawn, consumed or discharged.
Locations are retained as official free text with `location_precision=text_only`;
they are not coordinates for wells or intakes. A separate, default-hidden
`permit_locations` layer contains 12 conservative OpenStreetMap name matches
for holder premises, covering 14 permit rows. Every point is labelled as a
candidate company/facility location—not a verified well, intake, discharge
outlet or place of actual water use. Ambiguous, retail-only and cross-district
matches are withheld.

**Model-derived observation values are not gauged.** ERA5-Land and GloFAS are
physical models constrained by observations, while CHIRPS is a satellite/gauge-
informed gridded rainfall product. They are legitimate evidence about real
conditions, and the agent reports them as real — but it says *modelled*,
*gridded estimate* or *reanalysis*, never *measured*, and notes that they smooth
the local extremes that matter in mountain terrain. GHCN rows are the separate
measured-meteorology exception.

**Climate reference locations are derived, not an official network.** Armenia's
river gauge network is run by the Hydrometeorology and Monitoring Center SNCO
and is not published as open geodata; its portal (`emi.am`) and the national
open-data portal (`data.gov.am`) do not resolve, and Armstat's PxWeb API returns
500. OpenStreetMap's Armenian `monitoring_station` nodes turned out to be
seismic, weather and air-quality sites — none are water gauges. So these points
stand in for a gauge network.

### Adding a source

`scripts/fetch_cadastre.py`, `scripts/fetch_permits.py` and
`scripts/geocode_permit_holders.py` are the worked
examples. The pattern:

1. Fetch the page and keep a dated raw snapshot under `$OPENWATER_DATA_ROOT/raw`.
2. Parse its tables into typed rows. Measurements go to
   `data/seed/observations_<source>.csv`; legal records such as permits get
   their own model and file rather than being disguised as measurements.
3. Register the source, and any metrics it introduces, from the same script.

Permit-holder matching is an optional offline stage. It queries Nominatim in a
single thread at no more than one request per 1.1 seconds, caches every response
and writes a full matched/unmatched audit report before updating the small map
snapshot. It is never called by the running application.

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
- `OPENWATER_ANSWER_REPAIR_ROUNDS` — optional bounded retries after the
  deterministic grounding gate rejects a draft answer (default: `2`).

### 3. Data

The demo snapshots in `data/seed/` are committed, so **you can skip this** —
it is only needed to refresh from upstream.

```bash
python scripts/fetch_raw_data.py && python scripts/build_seed_data.py && python scripts/fetch_observations.py && python scripts/fetch_cadastre.py && python scripts/fetch_permits.py
```

The wider data bank is fetched by one script per source, each independent —
run any one without touching the others:

```bash
python scripts/fetch_ghcn.py && python scripts/fetch_chirps.py && python scripts/fetch_geonode.py && python scripts/fetch_yerevan.py && python scripts/fetch_aquastat.py && python scripts/fetch_sevan_quality.py
```

Each follows the pattern `fetch_cadastre.py` established: keep a dated raw
snapshot under `$OPENWATER_DATA_ROOT/raw`, write rows to
`data/seed/observations_<source>.csv` or a new layer GeoJSON, and register the
source and its metrics from the same script. The datastore globs
`observations*.csv`, so a new source is a new file and a failed fetch cannot
corrupt data that already loaded.

The three stages are separate on purpose: `fetch_raw_data` downloads upstream
extracts (~80 MB including HydroRIVERS), `build_seed_data` is offline and
deterministic, and `fetch_observations` calls the Open-Meteo APIs for the time
series. Raw extracts and full-resolution intermediates go to
`$OPENWATER_DATA_ROOT`; only the simplified snapshots land in the repo.

`fetch_observations` is rate-limited by Open-Meteo and backs off automatically;
a full run takes a few minutes.

`fetch_permits` walks the cadastre's 105-page ASP.NET/Telerik grid while
carrying each response's view state forward. It keeps all raw HTML and a
manifest under `$OPENWATER_DATA_ROOT/raw/swcadastre_permits_<date>/`, removes
exact duplicate rows, reports rejected rows, and commits only the Yerevan
abstraction-location subset.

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

Permit questions are available through the agent, the deterministic tool API,
and `GET /api/permits`, `GET /api/permits/summary`, and
`GET /api/permits/{permit_id}`. For example: “Summarize active Yerevan permits
by purpose.” The official permit records remain text-only. Turn on **Permit
holder candidates (not intakes)** to see the separately sourced subset of named
company/facility matches; clicking one shows the warning and linked permit ids.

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
8. Summarize the active Yerevan water-use permits by purpose, and make clear
   whether the volumes are licensed maxima or actual water use.

Question 4 is the multi-step one: it typically runs 5–6 tool calls and updates
the map. Question 3 is where the grounding shows — the agent reports the
declines *and* flags when every point moved together, which is the seasonal
cycle rather than a site-specific change. Question 7 is checkable against
published figures: the traced Sevan catchment comes out at 4,759 km² against a
published ~4,900 km². Question 8 exercises the permit pipeline without
inventing permit map points.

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
    │            ├── tools/permits.py      search and licensed-quantity summaries
    │            └── tools/registry.py     schemas, dispatch, operation trace
    │
    ├── grounding.py ── validates numeric claims against operation records
    │
    ▼
mapactions.py ── validates every requested map change against real feature ids
    │
    ▼
answer status + validated claims + data gaps + evidence + operations + map actions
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
- Every analysis call creates a machine-readable operation record. Numeric
  prose must cite an exact claimable fact whose operation, entity, metric,
  statistic, value, unit, date and source all match that record.
- A second prose guard catches numbers omitted from structured claims. Invalid
  drafts are rejected for bounded repair; if repair fails, the unsupported
  draft is withheld rather than returned with a warning.
- Answers explicitly report `answered`, `partial`, or `unavailable`; an
  unavailable answer must include a structured data gap.
- Permit-number identifiers must appear in a permit tool result, while every
  permit count or quantity must match a claimable fact computed by code.
- Permit totals are always labelled licensed maxima; missing quantities remain
  missing and are never converted to zero.

---

## Testing

```bash
conda activate openwater-mvp && pytest
```

214 deterministic tests cover polygon intersection, exact category counts,
clipped lengths, distance queries, period aggregation and comparison,
missing-data behaviour, region priority, source inventory and unique record
ids, tool dispatch, adversarial numeric grounding, invalid-draft repair, permit
parsing and aggregation, source ids on evidence, and map-action validation.

The end-to-end demo questions call the real model, so they are opt-in:

```bash
OPENWATER_LIVE_AGENT=1 pytest tests/test_demo_questions.py -v
```

For a quick pre-demo scorecard, run three high-signal cases concurrently:

```bash
python scripts/evaluate_demo_questions.py --quick
```

This checks grounded Sevan arithmetic, GHCN measured-meteorology provenance,
and refusal of an unavailable Hrazdan nitrate request. It prints a compact
scorecard and writes `quick-eval.json` plus `quick-eval.md` under
`$OPENWATER_DATA_ROOT/outputs/`. It is a smoke benchmark, not a replacement for
repeated evaluation.

To measure how reliably the agent meets the demo expectations across repeats:

```bash
python scripts/evaluate_demo_questions.py --repeats 3 --output demo-eval.json
```

The JSON keeps full operation records and reports grounding validity separately
from smoke-test pass rate, plus answer-status counts, analysis-operation count,
mean/p95 latency, tokens and provider-reported cost. These dimensions stay
separate so a fast but poorly grounded run cannot hide inside one score.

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

Not implemented, per the MVP plan: crowdsourced reports, verified permit-intake
or discharge-outlet coordinates, a comprehensive company/industrial-facility
layer, authentication, RAG or vector search, multi-agent systems, automated
ingestion infrastructure, and production deployment. The limited holder-name
matches do not fill the permit register's coordinate gap.

## Known limitations

- **Official monitoring coverage is still narrow.** The cadastre supplies
  Sevan/reservoir observations and permits, and the Ministry supplies Sevan
  ordinal quality classes for Jan 2022–Feb 2023. The quality rows contain no
  chemical concentrations and cover no other river or lake. Permits are
  licensed maxima—not actual-use monitoring. Groundwater layers are static
  zones/depth bands, not level, storage, withdrawal or trend measurements;
  Yerevan utility layers do not report live supply or household service.
- **Permit-holder candidates are not permit locations.** Only 12 of 62 holder
  names matched conservatively, covering 14 of 79 permit rows. The points show
  named premises or feature centroids from OpenStreetMap; 50 holders remain
  unmatched, including three private individuals that were never queried.
- **Modelled/gridded values are not gauge readings.** ERA5-Land (~9 km), GloFAS
  (~5 km) and CHIRPS smooth local extremes that matter in mountain terrain.
  NOAA GHCN does provide measured meteorology at 53 real station locations,
  but those stations are not river-flow or water-level gauges.
- **Discharge coverage is partial by design** — only cross-validated reaches
  carry a daily series. This is a deliberate refusal to publish doubtful
  numbers, not missing work.
- **Climate reference locations are derived** and do not correspond to real
  gauges; they remain separate from the real GHCN weather-station layer.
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

The State Water Cadastre permit register is integrated. Checked and confirmed
available, not integrated in this pass: HydroBASINS
(watershed polygons, 344 MB), HydroLAKES (lake volume and depth, 782 MB), JRC
Global Surface Water (extent change 1984–2021), RiverATLAS (~280 attributes per
reach, 2.3 GB). Checked and unusable: `data.gov.am` and `emi.am` (do not
resolve), GRanD via globaldamwatch (does not resolve).
