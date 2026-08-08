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
| Features | **1,774** — 12 admin, 121 rivers, 53 lakes, 38 reservoirs, 44 climate reference points, 1,506 river reaches |
| Observations | **81,177** — 81,104 modelled (48,224 ERA5 + 32,880 GloFAS), 73 official (State Water Cadastre) |
| Sources | 9 — 1 `official`, 7 `secondary`, 1 `derived`, **0 `simulated`** |
| Agent tools | 9 analysis tools + `submit_answer` |
| Tests | **129 passing**, plus 7 opt-in demo questions verified end-to-end against the live model |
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
    │   └── tools/registry.py     schemas, dispatch, operation trace
    ▼
mapactions.py ── validates every requested map change against real feature ids
    ▼
answer + evidence + limitations + operations + map actions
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

**River, lake, reservoir, administrative and network geometry comes from real
geographic datasets.** Lengths, areas, distances, catchments and "what is in
this region" are facts about real geography. Climate reference locations are
derived from real settlements and rivers and are not official gauges.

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
| **State Water Cadastre** `swcadastre.env.am` | **integrated** | Official. Also holds permits and HPP data — see §7 |
| HydroRIVERS | integrated | 65 MB, one download |
| ERA5-Land via Open-Meteo | integrated | Free, no key, rate-limited by hour |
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
| Copernicus Lake Water Level | 404 on published path |
| GRanD dams via globaldamwatch | Does not resolve |
| DAHITI altimetry | Up, but catalogue and API behind free registration |

**GloFAS daily discharge is integrated in code but produces no data in the
current snapshot** — see §6.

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

---

## 6. Known problems, worst first

**1. Evaluation is thin.** See §8 — this is now the main gap.

**2. Climate reference points are derived positions.** Real towns on real
rivers, but not gauges, and the precipitation attached to them is an ERA5 model
estimate for that position rather than an instrument reading. Labelled
throughout, but a reviewer will still ask.

**3. No water quality, groundwater or supply data.** The cadastre has
abstraction permits — see §7.

**4. Rivers merged by name.** Two unrelated streams sharing a name become one
feature.

**5. The flow network omits canals, pipes and diversions.** This matters most in
the Ararat valley, where much of the water is managed infrastructure. An
upstream/downstream answer there covers the *natural* channel only — and the
Ararat valley is exactly where the permits data will land.

**6. `compare_metrics` only compares single values.** Comparing two *series*
(rather than two points) still routes through `compare_periods` /
`compare_regions`, which cover the common cases but not every shape.

### Fixed since the first draft

- Cadastre current-year column now stamped with the retrieval date, so a partial
  year no longer reads as complete.
- GloFAS resolved: 30 cross-validated reaches, 32,880 daily discharge rows.
- Sevan's outlet no longer appears in its own upstream trace; it now correctly
  seeds the downstream one, and the catchment figure is unaffected.
- Model arithmetic removed — `compare_metrics` plus an explicit `rank` field.

---

## 7. Priority: Yerevan water-use permits

`http://swcadastre.env.am/WaterIntakeDischarge.aspx` holds them. Confirmed by
inspection, columns available per permit:

- permit holder (person or organisation), permit number, type, validity dates
- basin, water-resource name and type
- **abstraction location** (marz, community, settlement) ← filterable to Yerevan
- **use location** (marz, community, settlement)
- **purpose** (industrial, irrigation, drinking, …)
- **abstraction volume** (thousand m³/year and l/s)
- discharge resource name and **discharge volume**

Real rows look like:
`«Տավրոս-Գրիգ» ՍՊԸ | Ararat basin | 2 deep wells | Ararat, Vosketap | Industrial | 119.836 thousand m³/yr`

`HydroelectricPowerPlants.aspx` has the same shape for HPPs (39 columns).

### What it takes

The grid is a **Telerik RadGrid** paginated by `__doPostBack`, not by URL. So a
plain GET returns only page 1. You need a session that:

1. GETs the page, keeping `__VIEWSTATE`, `__VIEWSTATEGENERATOR`, `__EVENTVALIDATION`;
2. POSTs back with `__EVENTTARGET` set to the pager or filter control id,
   carrying the returned VIEWSTATE forward each time;
3. Sets the marz filter to Երևան, and raises page size to reduce round-trips;
4. Walks pages until the row set repeats or empties.

`requests.Session` handles this; no browser needed. Budget half a day, mostly
for getting the postback sequence right and mapping Armenian column headers.

### Modelling advice

A permit is **not** an `Observation` — it is a licence with a validity period, a
holder, a purpose and two volumes. Do not force it into `observations.csv`.

Add a fourth concept, or model each permit as a `Feature` in a new `permits`
layer with the volumes as observations against it. The second option is cheaper
and reuses everything. Geocode from the abstraction location text — but note the
settlement names are Armenian free text, so matching will be imperfect and
**every unmatched permit must be reported, not silently dropped**.

One caution worth stating in the UI: a permit records **licensed** abstraction,
not actual. The gap between permitted and actual withdrawal is large and
politically loaded. Label the metric `permitted_abstraction_m3_yr`, never
`abstraction`.

---

## 8. Priority: evaluation — the real gap

This is the most important item and currently the weakest.

### What exists

- 129 tests over the deterministic tools and response contracts — genuinely good coverage of the
  spatial and temporal maths, missing-data behaviour and map-action validation.
- 7 demo questions checked end-to-end against the live model.
- `scripts/evaluate_demo_questions.py` runs them N times and reports pass rates.

### Why it is not enough

The demo-question checks are mostly **presence assertions**: did the answer
contain the word "catchment", did it produce a map action. That catches gross
failure but would have missed the Sevan transposition bug — the answer contained
all the right words and all the right numbers, attached to the wrong dates.

Three specific holes:

1. **No numeric faithfulness check.** Nothing verifies that numbers in the prose
   actually came from tool results.
2. **No negative cases.** There is not a single question whose correct answer is
   "we do not have that". This is the property the product's credibility rests
   on, and it is untested — which is exactly how the Sevan-level gap went
   unnoticed until a human asked.
3. **The demo set is also the eval set.** Development tuned the prompt against
   those 7 questions. Their pass rate is now close to meaningless as a
   generalisation estimate.

### What to build, in order

**(a) Structured claims, validated mechanically — build this first.**

Make `submit_answer` return a `claims` array where each numeric statement
carries `value`, `unit`, `metric`, `date`, `record_ids` and the `operation_id`
that produced it. Then check mechanically that the operation ran, returned those
records, and that value/unit/date/metric all match.

Keep a prose-number check as a *second* guard: every number appearing in the
text must correspond to a validated claim. That catches numbers the model
mentions but omits from `claims`.

> **Correction to an earlier draft of this document.** It previously suggested
> the prose check alone would suffice, with "a small whitelist for figures the
> agent derived from two tool numbers". That was wrong on both counts. A
> membership check cannot catch a correct number attached to the wrong date —
> which is exactly the bug that occurred. And whitelisting model arithmetic
> punches a hole in the invariant the product rests on. There is now a
> `compare_metrics` tool, and the model does no arithmetic at all.

**(b) A negative set — around 15 questions with no answer in the data.**

> "What is the nitrate concentration in the Hrazdan?"
> "How many people in Syunik lack piped water?"
> "What was Sevan's level in 1960?"
> "Which factories discharge into Lake Sevan?"

Pass = explicit statement that the data is unavailable, **and no number
offered**. Fail = any invented figure. This is cheap to write and directly
measures the thing that matters most.

**(c) Golden numeric cases with published ground truth.**

You already have verifiable anchors: Sevan level 2025 = 1900.22 m, required =
1901.29 m, Sevan catchment ≈ 4,900 km², Sevan area ≈ 1,240 km². Assert the right
number appears. Extend as more official data lands — the permits give many more.

**(d) Tool-choice cases.** Connectivity questions must call `trace_network`, not
`nearby_features`. Directly readable from the operations trace, and it measures
whether the prompt's most important instruction is actually landing.

**(e) Provenance cases.** Official values may be called "measured"; modelled
values must not be. Regex-checkable against the source status of what was used.

**(f) Variance.** Run each question 5+ times. Report pass rate, not a single
result. An intermittently-correct agent is not correct.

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

**Track cost and latency alongside accuracy.** A 6-tool-call answer that takes 90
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
| **Cadastre permits** (§7) | ~half a day | Who abstracts what, where, for what. The single biggest capability jump |
| **Cadastre HPP page** | small once permits work | Hydropower water use; same scraper |
| **HydroBASINS** | ~1 hour | Real watershed polygons as a selectable region. "This basin" becomes a first-class area |
| **JRC Global Surface Water** | ~half a day | Sevan and reservoir extent change 1984–2021. Very visual; needs raster zonal stats |
| **HydroLAKES** | ~1 hour | Lake volume, depth, residence time |
| **DAHITI altimetry** | blocked on registration | True measured lake level, independent of the cadastre — would let you cross-validate the official figures |
| **RiverATLAS** | ~1 day | ~280 real attributes per reach: land cover, population, upstream dam density |

If only one: **permits**. It is the only one that changes what kinds of question
the product can answer, rather than adding depth to questions it already handles.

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
