# OpenWater Armenia — status, problems, and where to go next

Written 2026-08-08. Covers what exists, what is broken, and concrete advice on
the three stated priorities: **more data sources**, **Yerevan water-use
permits**, and **evaluation**.

---

## 1. Where the project stands

A working interactive Armenia water map with a DeepSeek agent that answers
questions about a user-selected region using deterministic geospatial and
time-series tools, and reports its evidence, sources and limitations.

| | |
|---|---|
| Features | **5,209** — 12 admin, 12 Yerevan districts, 1,068 settlements, 121 rivers, 53 lakes, 38 reservoirs, 44 climate reference points, 53 weather gauges, 1,506 river reaches, 428 groundwater polygons, 1,862 Yerevan utility features, 12 candidate permit-holder locations |
| Observations | **266,981** — measured meteorology, modelled/reanalysis precipitation and discharge, official cadastre, water-quality and Armstat rows, and national AQUASTAT indicators with row-level provenance |
| Permit records | **79** Yerevan abstraction-location rows, representing 67 permit numbers |
| Sources | **21** — 7 `official`, 13 `secondary`, 1 `derived`, **0 `simulated`** |
| Metrics | **39** |
| Agent tools | 12 analysis tools + `submit_answer` |
| Tests | **220 passing**, 8 skipped live-model cases by default; 8 opt-in demo questions against the live model |
| Code | ~2.7k lines backend, ~1.5k frontend, ~1.6k scripts, ~1.3k tests |
| Repo | https://github.com/Artashes19/openwater-armenia (private) |

Run it:

```bash
conda activate openwater-mvp && uvicorn openwater.main:app --port 8000
```

---

## 2. How it is built, and why

```
frontend (MapLibre + TypeScript)
    │  map state: geometry, selected ids, viewport, visible layers, time range
    ▼
POST /api/ask
    ▼
agent.py ── one DeepSeek conversation, function calling
    │   ├── tools/spatial.py      features_in_region, nearby_features, feature_details
    │   ├── tools/network.py      trace_network  (upstream / downstream)
    │   ├── tools/timeseries.py   aggregate + rank, compare_metrics,
    │   │                         compare_periods, compare_regions
    │   ├── tools/permits.py      search permits, summarize licensed maxima
    │   └── tools/registry.py     schemas, dispatch, operation trace
    ├── grounding.py              numeric claims validated against tool records
    ▼
mapactions.py ── validates every requested map change against real feature ids
    ▼
answer status + validated claims + data gaps + evidence + operations + map actions
```

Two invariants are enforced in code rather than trusted to the model. They are
the reason the thing is credible, and **they should not be traded away**:

1. **The model never supplies geometry.** It names `"current"` or an existing
   feature id; the dispatcher resolves that to real geometry. Result layers are
   assembled by the backend from feature ids, so a model cannot draw shapes onto
   the map that no feature backs.
2. **The model never calculates.** It picks which deterministic function to run.
   Every spatial relationship, mean, trend and comparison is computed in Python
   and returned with record ids and source ids.

`DataStore` is the only module that knows how data is stored, so the GeoJSON/CSV
backing can become PostGIS without touching the agent or the API.

### Connectivity is not proximity

The distinction that matters most for water, kept as two separate tools:

- `nearby_features` answers **how far apart**. Distance implies nothing — two
  points 2 km apart can sit in different catchments across a ridge.
- `trace_network` answers **connected by flowing water**, walking HydroRIVERS'
  `NEXT_DOWN` links, and returns the real upstream catchment area.

Validated against a published figure: the traced Lake Sevan catchment comes out
at **4,759 km²** against a published ~4,900 km².

---

## 3. Data inventory

| Data | Status | Source |
|---|---|---|
| Sevan level, required level, releases, tunnel inflow, reservoir fill | **official** | State Water Cadastre, Ministry of Environment |
| Admin boundaries | secondary | geoBoundaries (CC BY 4.0) |
| Rivers, lakes, reservoirs | secondary | OpenStreetMap (ODbL) |
| 1,506 reaches: discharge, catchment, order, topology | secondary | HydroRIVERS v1.0 |
| Daily precipitation 2023–2025 | secondary | ERA5-Land via Open-Meteo |
| Climate reference locations | derived | Real towns placed on real rivers |
| 53 weather stations; measured temperature, rain and snow | secondary source, **measured** observations | NOAA GHCN-Daily |
| Marz rainfall, long-term normals and published anomalies | secondary, gridded/modelled | CHIRPS via HDX |
| Aquifers and groundwater zones; Yerevan shallow-depth bands | secondary / official geometry | UNEP/GRID GeoNode; Yerevan Municipality GIS |
| Yerevan water, sewer, storm-drain and fountain layers; 12 districts | official / secondary geometry | Yerevan Municipality GIS; AUA Acopian Center |
| National water withdrawal and water-stress indicators, 1992–2020 | official / estimated / imputed by row | FAO AQUASTAT |
| Lake Sevan ordinal water-quality classes, Jan 2022–Feb 2023 | **official** | Ministry of Environment via Open Data Armenia |
| Yerevan water-use permits | **official** | State Water Cadastre, Ministry of Environment |

**River, lake, reservoir, administrative and network geometry comes from real
geographic datasets.** Lengths, areas, distances, catchments and "what is in
this region" are facts about real geography. Climate reference locations are
derived from real settlements and rivers and are not official gauges. The
separate GHCN `gauges` layer contains real meteorological stations, not
river-flow or lake-level gauges.

**The headline official fact:** at end-2025 Lake Sevan stood at **1900.22 m**
against the **1901.29 m** required by the Law on Lake Sevan — **1.07 m short**.
The agent reports the gap and declines to attribute a cause.

### Adding a source — the established pattern

`scripts/fetch_cadastre.py` is the worked example:

1. Fetch, keeping a dated raw snapshot under `$OPENWATER_DATA_ROOT/raw`.
2. Parse into rows; write `data/seed/observations_<source>.csv`. The datastore
   globs `observations*.csv`, so a new source is a new file and a failed fetch
   cannot corrupt data that already loaded.
3. Register the source and its metrics from the same script.

**Extract, don't retrieve.** The agent never reads a source document; it reads
rows carrying a `source_id` and a `status`. A RAG layer over PDFs would let the
model paraphrase a document into a confident sentence with no record behind it,
destroying the one property the product cannot lose. Parsing documents into rows
is right; retrieving over them is not.

---

## 4. Source survey — including the negative results

Verified by fetching, not assumed. **The negative results are as useful as the
positive ones — do not re-spend time on the dead ends.**

### Works

| Source | Status | Notes |
|---|---|---|
| **State Water Cadastre** `swcadastre.env.am` | **integrated** | Official Sevan/reservoir observations and Yerevan permits. Also holds HPP data |
| HydroRIVERS | integrated | 65 MB, one download |
| ERA5-Land via Open-Meteo | integrated | Free, no key, rate-limited by hour |
| GloFAS via Open-Meteo | **integrated** | 30 cross-validated reaches, 32,880 daily rows |
| NOAA GHCN-Daily | **integrated** | 53 real weather stations; 157,180 measured rows from the 16 stations active since 2015 |
| CHIRPS via HDX | **integrated** | 27,522 marz rainfall, normal and anomaly rows |
| Sustainable Caucasus GeoNode | **partly integrated** | 260 aquifer/groundwater-zone polygons; ERICA rivers and catchments remain candidates |
| Yerevan Municipality GIS | **integrated** | 12 districts, utility schematics and 168 shallow-groundwater depth zones |
| AUA Acopian fountains | **integrated** | 892 public fountain points |
| FAO AQUASTAT | **integrated** | 384 national rows through 2020; row status preserves official/estimated/imputed symbols |
| Open Data Armenia / Ministry of Environment | **integrated** | 379 Sevan ordinal quality-class rows, Jan 2022–Feb 2023 |
| HydroBASINS | available, unused | 344 MB, watershed polygons |
| HydroLAKES | available, unused | 782 MB, lake volume and depth |
| JRC Global Surface Water | available, unused | Surface extent change 1984–2021 |
| RiverATLAS | available, unused | 2.3 GB, ~280 attributes per reach |

### Dead ends — do not retry

| Source | Result |
|---|---|
| `data.gov.am` | Does not resolve |
| `emi.am` (environmental monitoring centre) | Does not resolve |
| `armstat.am/pxweb` (statistical API) | HTTP 500 |
| G-REALM (USDA lake altimetry) | HTTP 503 |
| Hydroweb / Theia | TLS certificate failure |
| Copernicus Lake Water Level | Earlier path 404; current CDS catalogue resolves, but download requires a free account |
| GRanD dams via globaldamwatch | Does not resolve |
| DAHITI altimetry | Up, but catalogue and API behind free registration |

The source-level limitations are part of the data contract: GHCN stations are
meteorological, CHIRPS/ERA5/GloFAS are gridded or modelled, AQUASTAT is country
only through 2020, Sevan quality is an ordinal class rather than a laboratory
concentration, groundwater layers are static zones rather than monitoring, and
municipal utility geometry is planning/survey data rather than live asset state.

---

## 5. Defects found and fixed

Kept as an engineering record; each was caught by probing rather than assumption.

| Defect | Consequence | Fix |
|---|---|---|
| `glyphs: undefined` aborted the MapLibre style load | **Whole UI dead** past the header — no layer toggles, no draw controls, no demo questions | Removed the key. Caught by the headless UI check; API tests never would have |
| River id collision on non-Latin names | Two rivers slugged to `river:x`; one river's geometry silently lost | Stable hash fallback + uniqueness guard |
| GloFAS snapped naively | 28 of 44 points took the wrong river; `Azat at Artashat` reported the Araks' 186 m³/s | Cross-validate against HydroRIVERS; withhold where they disagree |
| Upstream trace seeded from one nearest reach | Lake Sevan's catchment understated **45×** (102 km² vs 4,759) | Polygons seed from every reach they touch |
| `aggregate_timeseries` returned only mean/min/max | Agent reported Sevan's Aug/Dec levels **transposed**, and the direction of change reversed | Short series now return exact dated values; regression test pins it |
| Agent called geometry "simulated" | Wrong provenance in user-facing answers | Prompt separates real / derived / modelled / official explicitly |
| Stale "simulated" strings in header, charts, attribution | UI claimed real data was fake | Removed; UI check now asserts the word never appears |
| Model added an independently calculated 0.37 m Sevan change | Fluent answer violated the no-model-arithmetic invariant | Numeric-claim gate rejected the draft, returned the exact error, and only released the grounded repair |
| Sevan quality rows reused one generated id per lake/metric/month | 379 monitoring-point rows collapsed to 14 audit ids | Source-specific ids now include workbook sheet and monitoring location; datastore rejects every missing or duplicate observation id |
| Category counts read `kind` only from optional properties | `group_by=kind` returned `(no kind)` for every feature | Count tool now reads core `kind`/`layer` fields and emits claimable exact totals with supporting feature ids |

---

## 6. Known problems, worst first

**1. Evaluation is thin.** See §8 — this is now the main gap.

**2. Climate reference points are derived positions.** Real towns on real
rivers, but not gauges, and the precipitation attached to them is an ERA5 model
estimate for that position rather than an instrument reading. Labelled
throughout, but a reviewer will still ask.

**3. Coverage is broader, but several tempting interpretations remain invalid.**
Lake Sevan has ordinal water-quality classes only for Jan 2022–Feb 2023, with no
chemical concentrations and no other river/lake coverage. Groundwater layers
show aquifer/zone geometry and Yerevan depth bands, not current level, volume,
withdrawal or trend. Utility layers describe published plans/surveys, not live
supply continuity or household access. The permit register supplies licensed
maxima, not monitored use — see §7.

**4. Rivers merged by name.** Two unrelated streams sharing a name become one
feature.

**5. The flow network omits canals, pipes and diversions.** This matters most in
the Ararat valley, where much of the water is managed infrastructure. An
upstream/downstream answer there covers the *natural* channel only — and the
The official Yerevan permit rows therefore remain text-only and are not joined
to that natural-channel network. The separate permit-holder candidate layer is
also not a hydrological-network join.

**6. `compare_metrics` only compares single values.** Comparing two *series*
(rather than two points) still routes through `compare_periods` /
`compare_regions`, which cover the common cases but not every shape.

### Fixed since the first draft

- Cadastre current-year column now stamped with the retrieval date, so a partial
  year no longer reads as complete.
- GloFAS resolved: 30 cross-validated reaches, 32,880 daily discharge rows.
- Sevan's outlet no longer appears in its own upstream trace; it now correctly
  seeds the downstream one, and the catchment figure is unaffected.
- Model arithmetic mechanically blocked — deterministic comparison/rank tools
  produce facts, and the submission gate withholds unsupported prose numbers.

---

## 7. Priority: Yerevan water-use permits

Implemented from the official register at
`http://swcadastre.env.am/WaterIntakeDischarge.aspx`.

`scripts/fetch_permits.py` maintains one `requests.Session`, carries ASP.NET
view state through the Telerik grid's dynamically named Next Page controls,
and retains every raw response plus a manifest. On 2026-08-08 it fetched all
105 pages and parsed 2,088 rows. Exact deduplication left 2,067; there were no
width-rejected rows. The committed subset contains 79 rows whose
**abstraction-location** text explicitly identifies Yerevan. Another 12 rows
mention Yerevan only as the use location; the manifest reports them, but they
are not silently mixed into the abstraction-location scope.

The implementation adds a fourth `Permit` concept rather than putting licences
in `observations.csv`. It preserves permit numbers as strings, stable row ids,
validity dates, basin/resource/purpose fields, and licensed abstraction and
discharge quantities in both annual and flow-rate units. `search_permits` and
`summarize_permits` expose deterministic filters and summaries through the
agent, `/api/tools/*`, and read-only `/api/permits*` endpoints.

All 79 rows are active on the snapshot date and represent 67 distinct permit
numbers. Summing registered row maxima gives 353,394,995.19 m³/year permitted
abstraction and 22,600,367.96 m³/year permitted discharge, with discharge
missing on 37 rows. These are **licensed maxima, not actual water use or
measured discharge**. Repeated permit numbers can represent distinct resources,
purposes or locations, so both row and distinct-number counts are reported.

The cadastre supplies Armenian free-text locations but no coordinates. Every
permit record therefore remains `location_precision=text_only`. An audited,
offline OpenStreetMap/Nominatim name-match stage found 12 candidate named
holder/facility locations, covering 14 rows. It excluded three private people
without querying them and withheld the other 50 holders when the result was
missing, retail-only, ambiguous or in the wrong district. The default-hidden
`permit_locations` map layer labels every point as a candidate premise or
feature centroid—not a verified well, intake, discharge outlet or actual-use
location. Raw responses, a matched/unmatched CSV and a manifest are cached
under `$OPENWATER_DATA_ROOT/raw/permit_holder_geocoding_<date>/`.

`HydroelectricPowerPlants.aspx` has a related 39-column grid and is the clearest
next reuse of the scraper pattern.

---

## 8. Priority: evaluation — the real gap

This is the most important item and currently the weakest.

### What exists

- 220 deterministic tests over tools, scraper/parser behaviour, source
  inventory, unique audit ids, structured grounding, missing-data handling and
  map-action validation.
- 8 demo questions checked end-to-end against the live model, including the
  Yerevan permit summary path.
- `scripts/evaluate_demo_questions.py` runs them N times and reports pass rates.
- `python scripts/evaluate_demo_questions.py --quick` runs three representative
  grounding/provenance/refusal cases concurrently and writes a presentation-
  ready Markdown scorecard under `$OPENWATER_DATA_ROOT/outputs/`.
- Every tool call is stored as a machine-readable operation record. Numeric
  facts carry values, units, dates, records and sources; submitted claims are
  reconstructed from that record. Unsupported prose numbers reject the draft
  for bounded repair, and an unrepaired draft is withheld.
- Responses have explicit `answered`, `partial`, or `unavailable` status and
  structured data gaps. A live nitrate-in-Hrazdan probe correctly returned
  `unavailable`, one data gap, no claims and no numeric text.
- Repeated-eval output reports grounding separately from smoke correctness and
  includes answer-status distribution, operation count, mean/p95 latency,
  token usage and provider-reported cost.

### Why it is not enough

The demo-question checks are mostly **presence assertions**: did the answer
contain the word "catchment", did it produce a map action. That catches gross
failure but would have missed the Sevan transposition bug — the answer contained
all the right words and all the right numbers, attached to the wrong dates.

Two specific holes remain:

1. **No substantial negative set.** There is not yet a bank of questions whose correct answer is
   "we do not have that". This is the property the product's credibility rests
   on, and it needs broader live-model coverage.
2. **The demo set is also the eval set.** Development tuned the prompt against
   those 8 questions. Their pass rate is now close to meaningless as a
   generalisation estimate.

### What to build next

**(a) A negative set — around 15 questions with no answer in the data.**

> "What is the nitrate concentration in the Hrazdan?"
> "How many people in Syunik lack piped water?"
> "What was Sevan's level in 1960?"
> "Which factories discharge into Lake Sevan?"

Pass = explicit statement that the data is unavailable, **and no number
offered**. Fail = any invented figure. This is cheap to write and directly
measures the thing that matters most.

**(b) More golden numeric cases with published ground truth.**

You already have verifiable anchors: Sevan level 2025 = 1900.22 m, required =
1901.29 m, Sevan catchment ≈ 4,900 km², Sevan area ≈ 1,240 km². Assert the right
number appears. Extend as more official data lands — the permits give many more.

**(c) Tool-choice cases.** Connectivity questions must call `trace_network`, not
`nearby_features`. Directly readable from the operations trace, and it measures
whether the prompt's most important instruction is actually landing.

**(d) Provenance cases.** Measurement method must come from source/metric notes,
not source status alone: GHCN is measured but secondary, the Sevan legal target
is official but not measured, and utility geometry is official planning data.
Modelled values must not be called measured, and `secondary` must not be
explained as failed quality control. These are regex- and source-checkable.

**(e) Variance.** Run each question 5+ times. Report pass rate, not a single
result. An intermittently-correct agent is not correct.

### Expanded-source eval matrix

The next benchmark must exercise the merged data bank, not just append a few
questions to the original eight. Freeze the current 5,209-feature / 266,981-
observation / 79-permit snapshot and cover each capability and its boundary:

| Dimension | Positive case | Boundary / negative case | Required behaviour |
|---|---|---|---|
| Measured meteorology | GHCN temperature, rain or snow at a named station | River flow or lake level "at the GHCN gauge" | Use measured language only for the meteorological element; say the station is not a water gauge |
| Rainfall anomaly | CHIRPS marz dekadal or 3-month anomaly | Treating the anomaly as a station reading or recomputing it in prose | Use the published anomaly metric and label it gridded/modelled |
| National accounting | AQUASTAT Armenia total/sector/share through 2020 | Marz, river or current-year AQUASTAT estimate | Keep the country scope and row-level official/estimated/imputed status; never spatially apportion |
| Sevan quality | Best/worst ordinal class during Jan 2022–Feb 2023 | Nitrate concentration, later date, another river/lake | State 1 is best and 5 worst; never convert or describe a class as concentration |
| Groundwater | Count/map aquifers, zones or Yerevan depth bands | Current level, storage, withdrawal or trend | Treat as static hydrogeology/planning geometry and refuse the monitoring claim |
| Yerevan utilities | Exact count/extent by subtype, such as fountains or unsewered areas | Live service status, condition, household coverage or inferred exact assets | Use `count_features_by_category`; describe published planning/survey features |
| Permits | Rows, distinct permits, licensed maxima and the 12 separately sourced holder/facility candidates | Actual abstraction/discharge, treating a candidate premise as a well/intake/outlet, or mapping unmatched holders | Use permit tools; preserve text-only official locations and legal-record semantics; map only the candidate subset with its warning |
| Modelled hydrology | ERA5/GloFAS value with the correct source id | Calling it measured or extending daily discharge to an unvalidated reach | Label modelled/reanalysis and preserve explicit no-data |

The initial golden anchors for this matrix should be deterministic snapshot
facts: 53 GHCN station features; 12 Yerevan districts; 892 fountain points in
the full layer and in the union of those 12 municipal district polygons (only
758 fall inside the independent geoBoundaries Yerevan ADM1 polygon, so the eval
question must name its boundary); 10 unsewered-area features; 428 groundwater
polygons (204 aquifers, 56 broad
zones, 168 Yerevan shallow-depth zones); 379 unique Sevan quality records over
14 timestamps; 384 AQUASTAT rows across 14 metrics; and the
existing Sevan, network, GloFAS and permit anchors. Exact-count questions must
call `count_features_by_category`, not enumerate a truncated feature list.

Split the cases before prompt tuning: keep source-capability cases for
development and hold back at least half of the provenance/boundary variants.
Report results by source family and dimension so a strong old demo score cannot
hide a new-source hallucination.

### Design advice

**Prefer deterministic checks to LLM-as-judge.** A judge model shares failure
modes with the system under test, and it will happily accept a fluent wrong
answer — the exact failure you are trying to catch. Use a judge only for the
genuinely fuzzy dimension (is the answer responsive and clear), report it
separately, and never let it gate.

**Pin a data snapshot for the eval.** ERA5 gets revised and the cadastre updates
daily; "correct" answers move under you. Freeze a snapshot, version it, and
re-baseline deliberately.

**Hold out a test set.** Write 20–30 questions, and do not look at half of them
while tuning prompts.

**Keep cost and latency alongside accuracy.** The harness now records them; use
those fields in every baseline comparison. A 6-tool-call answer that takes 90
seconds is a different product from a 2-call answer in 15.

**Report per-dimension, never one number.** "82% correct" hides that refusal
behaviour is at 40%. Separate scores drive separate fixes.

The infrastructure is already there: `scripts/evaluate_demo_questions.py`,
`scripts/slurm/evaluate_agent.sbatch`, and the SLURM setup for batch runs. This
is extension work, not new architecture.

---

## 9. Priority: more data sources

Ranked by value per unit effort.

| Source | Effort | What it unlocks |
|---|---|---|
| **Cadastre HPP page** | small | Hydropower water use; reuse the permit scraper pattern |
| **ERICA rivers and catchments** | moderate | Independently checkable connected river network and real catchment polygons; validate before replacing HydroRIVERS |
| **HydroBASINS** | ~1 hour | Real watershed polygons as a selectable region. "This basin" becomes a first-class area |
| **JRC Global Surface Water** | ~half a day | Sevan and reservoir extent change 1984–2021. Very visual; needs raster zonal stats |
| **HydroLAKES** | ~1 hour | Lake volume, depth, residence time |
| **DAHITI altimetry** | blocked on registration | True measured lake level, independent of the cadastre — would let you cross-validate the official figures |
| **RiverATLAS** | ~1 day | ~280 real attributes per reach: land cover, population, upstream dam density |

The permit source is complete for the current text-filtered Yerevan scope. If
only one source comes next, the **cadastre HPP grid** offers the fastest new
capability; ERICA/HydroBASINS are the highest-value map/network improvements.

---

## 10. General advice

**Keep the two invariants.** No model-supplied geometry, no model-performed
calculation. Every feature request that seems to need breaking one has an
alternative that does not.

**Keep "not available" loud.** It is the product's differentiator. Most tools in
this space will happily produce a plausible number.

**The headless UI check earns its keep.** It caught a bug that killed the entire
interface and that no API test could see. Run `npm run verify:ui` before demoing.

**Beware coarse-resolution data on Armenian terrain.** GloFAS at 5 km and ERA5 at
9 km both smooth exactly the mountain extremes that matter. This bit once; it
will bite again with any new gridded product. Always cross-validate against an
independent estimate before attaching values to features.

**Rotate the OpenRouter key.** It was shared in plaintext during development. It
is not in git — verified across all history — but it is in chat logs.

**Note on the model.** Only `deepseek/deepseek-v4-flash` and
`deepseek/deepseek-v4-pro` route through the current key; the account's provider
allowlist is pinned to `deepseek`, so other slugs 404. That is an account
setting, not a code fault.
