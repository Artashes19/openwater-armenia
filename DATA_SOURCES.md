# Data sources — current inventory and verified expansion candidates

Updated 2026-12-02 after the PostgreSQL 16 + PostGIS 3.5 production release.
Part 1 records the pre-expansion baseline, Part 2 documents verified expansion
sources, and Part 3 records negative results.

## Production Database Snapshot (PostGIS 16-3.5)

Loaded into PostgreSQL 16 + PostGIS 3.5 via `scripts/ingest_postgis.py` (with automatic
seed fallback when `DATABASE_URL` is unset):
- **23 registered sources** (including `src-yerevan-residential-permits` and
  `src-veolia-psrc-disclosures` alongside the 21 baseline & expansion sources)
- **41 metrics** (including `water_transit_loss_pct` and `building_permits_issued`)
- **5,265 spatial entities** across **13 layers** (including `residential_permits`:
  56 verified 2020–2026 Yerevan & Greater Yerevan multi-apartment complexes led by
  Defanse Housing, Millennium Park, Bedeck Shengavit/Davtashen/Nor Nork/Erebuni/Abovyan,
  Skyline EVN, Artlife Kempinski, Almast Residence, and Amanoo Nork-Marash)
- **267,024 time-series observations** (including Armstat 2024–2025 official national
  water balance; zero simulated values)
- **79 official Yerevan water-use permit rows** + **56 residential development records**
- **3,231 typed directed relations** (`flows_into`, `transfers_to`, `feeds`, `irrigates`,
  `supplies_drinking_water`, `drains_to`, `connected_river`, `located_in`,
  `nearby_supply_infrastructure`)

> **Strict methodological honesty:** Residential apartment water demand is computed
> from SNiP 2.04.02-84 / Armstat norms (`200 L/person/day`) and explicitly labeled as
> an engineering norm estimate — never metered consumption. Yerevan Municipality GIS
> layers (`src-yerevan-gis`, `src-yerevan-groundwater`) remain `redistributable=false`
> (view-only, blocked from bulk export with HTTP 403).

## Integration status

Eleven additional public sources are **integrated and shipping**, each with its own fetch
script, registered source record, metrics and tests:

| Source | Script | Landed |
|---|---|---|
| NOAA GHCN-Daily | `scripts/fetch_ghcn.py` | 53 gauges, 157,180 measured rows |
| CHIRPS via HDX | `scripts/fetch_chirps.py` | 27,522 rows, 11 marzes, with 1981– baseline |
| UNEP/GRID GeoNode | `scripts/fetch_geonode.py` | 260 aquifer/zone features |
| Yerevan Municipality GIS | `scripts/fetch_yerevan.py` | 970 utility features, 12 districts |
| Yerevan shallow groundwater | `scripts/fetch_geonode.py` | 168 depth-band polygons |
| AUA Acopian fountains | `scripts/fetch_yerevan.py` | 892 fountains |
| FAO AQUASTAT | `scripts/fetch_aquastat.py` | 384 national rows, 14 metrics |
| Ministry of Environment, Sevan quality | `scripts/fetch_sevan_quality.py` | 379 official status classes |
| OpenStreetMap via Nominatim | `scripts/geocode_permit_holders.py` | 12 candidate holder/facility points linked to 14 permit rows |
| OpenStreetMap settlements | `scripts/fetch_settlements.py` | 1,068 cities, towns, villages and hamlets |
| Statistical Committee of Armenia | `scripts/fetch_armstat_water.py` | 339 official per-marz water-use rows, 2019–2023 |

In the combined branch, these sources sit alongside the validated GloFAS series
and Yerevan permit register. The combined uncommitted snapshot now has **5,209
features / 266,981 observations / 79 permit rows / 21 sources / 39 metrics**,
including 12 separately sourced candidate permit-holder/facility points.
The 21 sources comprise 7 official, 13 secondary and 1 derived source; source
status is provenance, not measurement method. In particular, GHCN is measured
meteorology even though the redistribution source is classified secondary.

Still outstanding from Part 2: Copernicus lake altimetry (§E),
HydroLAKES/HydroBASINS/JRC (§F), and the ERICA river and catchment layers. The
cadastre permits in §D are now integrated for the Yerevan abstraction-location
scope.

---

## Part 1 — Pre-expansion baseline

These were the nine registered sources before this expansion, supplying 1,774
features and 48,297 observations at that point. They remain part of the current
21-source snapshot.

### Registered sources

| id | URL | Status | License |
|---|---|---|---|
| `src-swcadastre-sevan` | http://swcadastre.env.am/Sevan.aspx | **official** | Public sector information, RA |
| `src-geoboundaries-adm0` | https://www.geoboundaries.org/api/current/gbOpen/ARM/ADM0/ | secondary | CC BY 4.0 |
| `src-geoboundaries-adm1` | https://www.geoboundaries.org/api/current/gbOpen/ARM/ADM1/ | secondary | CC BY 4.0 |
| `src-osm-rivers` | https://overpass-api.de/api/interpreter | secondary | ODbL 1.0 |
| `src-osm-waterbodies` | https://overpass-api.de/api/interpreter | secondary | ODbL 1.0 |
| `src-hydrorivers` | https://www.hydrosheds.org/products/hydrorivers | secondary | HydroSHEDS License |
| `src-era5-precipitation` | https://open-meteo.com/en/docs/historical-weather-api | secondary | CC BY 4.0 (Copernicus) |
| `src-glofas-discharge` | https://open-meteo.com/en/docs/flood-api | secondary | CC BY 4.0 (Copernicus) |
| `src-derived-stations` | *(computed in-repo)* | derived | ODbL 1.0 (inherits OSM) |

### Endpoints the fetch scripts actually call

| Endpoint | Script |
|---|---|
| `https://www.geoboundaries.org/api/current/gbOpen/ARM/` | `fetch_raw_data.py` |
| `https://overpass-api.de/api/interpreter` | `fetch_raw_data.py` |
| `https://overpass.kumi.systems/api/interpreter` *(fallback)* | `fetch_raw_data.py` |
| `https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_eu_shp.zip` | `fetch_raw_data.py` |
| `https://archive-api.open-meteo.com/v1/archive` | `fetch_observations.py` |
| `https://flood-api.open-meteo.com/v1/flood` | `fetch_observations.py` |
| `http://swcadastre.env.am/Sevan.aspx` | `fetch_cadastre.py` |

At this baseline, one source was official and everything else was secondary or
derived. See the integration summary above for the current status counts.

---

## Part 2 — Verified expansion sources and remaining candidates

Ranked by how much they fix a known defect in `HANDOFF.md` §6.

---

### A. Sustainable Caucasus GeoNode — the highest-value find

**UNEP/GRID-Geneva + REC Caucasus. Open WFS, no registration, no API key.**

Base: `https://sustainable-caucasus.unepgrid.ch/geoserver/ows`

Query pattern (verified working):

```
?service=WFS&version=1.0.0&request=GetFeature
&typename=geonode:<LAYER>&outputFormat=csv&srs=EPSG:4326
```

`outputFormat` also accepts `SHAPE-ZIP`, `gml2`, `application/json`.

| Layer | Verified | Attributes | Fixes |
|---|---|---|---|
| `geonode:arm_rivers_erica` | **1,998 rows**, 19 MB | `Name, Type, Region, Basin, R_Basin, L_I, L_II, L_III` | §6.5 rivers-merged-by-name. ERICA is a *topologically correct, fully connected* network with hierarchical coding — not OSM segments glued by string match |
| `geonode:arm_catchmets` | **1,996 rows**, 17 MB | `WOC, Shape_Area, Shape_Leng` | Real nested catchment polygons. Today catchments are traced from HydroRIVERS; these are an independent check on the 4,759 km² Sevan figure |
| `geonode:lakes_and_reservoirs` | **verified**, 522 KB | `Name_eng, Latitude, Longitude, BMO, CAcode, RScode, Marz_ID, Region_ID` | Carries **BMO** (Basin Management Organization) and **Marz_ID** — the join keys the cadastre permits are organised by |
| `geonode:Groundwater_zones` | **56 rows** | `Id, Descript` | §6.4 — no groundwater data at all today |
| `geonode:Hydrogeology` | **204 rows** | `Area, Aquifer` | §6.4 — named aquifers |
| `geonode:l_water_s` / `l_water_w` | **73 rows** | `NUMERICUSE, Value, Unit` | Low-flow runoff layer, summer and winter. Directly relevant to scarcity questions |
| `geonode:all_rivers_by_basin` | present | — | Basin-level river grouping |

Catalogue entries with descriptions and provenance:
- https://data.opendata.am/dataset/sustc-27 — River Network System (ERICA)
- https://data.opendata.am/dataset/sustc-52 — River Catchment Areas (ERICA)
- https://data.opendata.am/dataset/sustc-103 — Lakes and Reservoirs (ERICA)
- https://data.opendata.am/dataset/sustc-480 — Low Water Runoff, summer
- https://data.opendata.am/dataset/sustc-482 — Low Water Runoff, winter

> **Note:** the `/download/<id>` shortcuts on that host return 404. Use the WFS
> endpoint above — it works. Licensing is stated per-layer in the GeoNode
> metadata rather than as a blanket licence; check before publishing. The
> runoff layers came from a GEF / Armenian Renewable Resources fund project.

---

### B. NOAA GHCN-Daily — a real station network

**This is the answer to §6.3, "observation points are synthetic positions".**

| File | URL |
|---|---|
| Station list | https://www.ncei.noaa.gov/pub/data/ghcn/daily/ghcnd-stations.txt |
| Per-element date ranges | https://www.ncei.noaa.gov/pub/data/ghcn/daily/ghcnd-inventory.txt |
| Per-station series | `https://www.ncei.noaa.gov/pub/data/ghcn/daily/by_station/<ID>.csv.gz` |

Verified: **53 Armenian stations** with true coordinates and elevation.
**16 still reporting into 2026.** Records reach back to **1891** (Gavar).

Live stations include `AMM00037717 SEVAN OZERO` (40.567, 45.000, 1917 m) —
a real meteorological station near Lake Sevan, not a lake-level or river-flow
gauge — plus Gavar, Vanadzor, Hrazdan, Armavir,
Sisian, Meghri, Ijevan, Aparan, Masrik, Tashir, Amasia.

Elements: `PRCP`, `TAVG`, `TMAX`, `TMIN`, `SNWD`. Temperature and snow depth
are **new metric classes** for this project, and snow depth matters a great
deal in Armenian hydrology.

> **Caveat, and it is a real one:** `PRCP` mostly ends in **2024**, while
> `TAVG/TMAX/TMIN` run to 2026. The other 37 stations went dark in 1988–1992
> when the Soviet network collapsed. So GHCN gives a *deep* baseline and real
> positions, but it does not replace ERA5 for the current year. Use both:
> ERA5 for recency, GHCN for the century-long normal.

---

### C. Open Data Armenia (`data.opendata.am`) — live CKAN

**This is not the dead `data.gov.am` in the handoff.** It is a working CKAN
instance: **823 datasets**, full REST API, no key.

```
https://data.opendata.am/api/3/action/package_search?q=water&rows=30
https://data.opendata.am/api/3/action/package_show?id=<slug>
```

| Dataset | Format | Verified | Note |
|---|---|---|---|
| [Ministry of Environment Monitoring of Rivers, Lakes and Reservoirs](https://data.opendata.am/dataset/daily-monitoring-of-rivers-lakes-and-water-reservoirs) | ZIP of PDFs | 5.4 MB, 26 PDFs | **Official.** Sevan inflow/outflow/level, reservoir volumes, and **river outflows measured twice a day**. Public domain |
| ↳ Sevan water quality, 2022–23 | XLSX | 185 KB | **Fixes §6.4** — first water-quality data of any kind |
| ↳ Sevan water balance 2016–20 | ZIP of PDFs | 1.4 MB | Annual balance sheets |
| [Armenia AQUASTAT](https://data.opendata.am/dataset/armenia-aquastat-data) | CSV | 98 KB | FAO: withdrawal, irrigation, environment/health, since 1992. Public domain |
| [Rainfall at subnational level (CHIRPS)](https://data.opendata.am/dataset/armenia-rainfall-indicators-at-subnational-level) | CSV | **61,281 rows** | **ADM2, 1981→present**, with long-term averages and anomaly percentages. CC-BY-SA |

**Why CHIRPS matters most of that list:** the app holds ERA5 for 2023–2025
only, so it can say a month was dry but not whether that is *unusual*.
CHIRPS ships `rfh_lta`, `r1q`, `r3q` — a 40-year baseline and the anomaly
already computed, at ADM2. That turns "less rain than last month" into "38%
below the long-term normal for this dekad".

> **The monitoring PDFs are the one item here that conflicts with the
> project's stated philosophy** ("extract into rows; don't retrieve").
> They are tables inside PDFs. Extracting them into `observations_*.csv` is
> consistent with the rule; running a retrieval layer over them is not. Also
> note the CKAN copy stops at **2023-04** — for current data, go to the
> ministry directly.

---

### D. State Water Cadastre — permits integrated, other pages still unused

Integrated for `Sevan.aspx` and the Yerevan abstraction-location subset of
`WaterIntakeDischarge.aspx`; the same fetch pattern applies to the remaining
pages. All were confirmed live during the source review.

| Page | Verified |
|---|---|
| http://swcadastre.env.am/WaterIntakeDischarge.aspx | 159 KB, ~45 rows on page 1, Armenian headers exactly as `HANDOFF.md` §7 documents |
| http://swcadastre.env.am/HydroelectricPowerPlants.aspx | 194 KB, ~39 rows page 1 |
| http://swcadastre.env.am/BMO.aspx | 7.5 KB — basin management plans, no table |
| http://swcadastre.env.am/Reports.aspx | 5.9 KB |
| http://swcadastre.env.am/BmoMap.aspx?Tp=1 | basin map |

The permit register is now a separate legal-record model with 79 Yerevan rows
representing 67 permit numbers. The permits carry
Ջրառի վայր (abstraction location: marz, community, settlement) and
Ջրօգտագործման վայր (use location), so they filter to Yerevan. Still behind
Telerik RadGrid `__doPostBack` pagination — see `HANDOFF.md` §7 for the
sequence. The implementation labels quantities `permitted_abstraction` and
`permitted_discharge`: they are licensed maxima, never actual use or measured
flow. Official permit locations remain free text. A separate OSM/Nominatim
name-match layer exposes 12 conservative candidate holder/facility premises
covering 14 permit rows; none is a verified well, intake, outlet or actual-use
location, and unmatched holders are withheld.

---

### E. Copernicus CDS — satellite lake water level

- Catalogue API verified: https://cds.climate.copernicus.eu/api/catalogue/v1/collections/satellite-lake-water-level
- Landing page: https://cds.climate.copernicus.eu/datasets/satellite-lake-water-level
- **1992 → present**, licence **CC-BY-4.0**

This is *not* the 404 path recorded in the handoff — the CDS route resolves.
Needs a free CDS account for the actual download. Would give Sevan an
independent level series 30 years deep, cross-checkable against the cadastre's
official figures — a genuine provenance win, since it lets the agent compare
two independent measurements of the same quantity.

DAHITI also has a dedicated Sevan page — https://dahiti.dgfi.tum.de/en/187/ —
live, still behind free registration as the handoff said.

---

### F. Already downloadable, still unused

Confirmed HTTP 200 today:

| Dataset | URL |
|---|---|
| HydroLAKES (volume, depth) | https://data.hydrosheds.org/file/HydroLAKES/HydroLAKES_polys_v10_shp.zip |
| HydroBASINS (watersheds) | https://data.hydrosheds.org/file/hydrobasins/standard/hybas_eu_lev01-12_v1c.zip |
| JRC Global Surface Water | https://global-surface-water.appspot.com/download |

### G. City level — Yerevan Municipality GIS (`gis.yerevan.am`)

**The municipality runs its own ArcGIS Enterprise portal, it is `access: public`,
and the water layers query without a token.** 200 services in the server
directory. This is the city-level source.

Base: `https://gis.yerevan.am/server/rest/services`

Query pattern (verified): `/<service>/FeatureServer/<layerId>/query?where=1=1&outFields=*&f=json`

| Service | Sub-layers | Verified | Attributes |
|---|---|---|---|
| `Hosted/Ջրամատակարարման_ցանցի_ուրվագիծ` **Water supply network** | `Ջրաղբյուր_պոմպակայան_ջրամբար` (source / pumping station / reservoir, polygon), `Ջրամատակարարման_ներքին_ցանց` (internal network, line), `Քաղաքը_սնող_ջրատարներ` (conduits feeding the city, line) | **n=36** | `anun` — **named reservoirs with elevation and capacity**, e.g. `Արին-Բերդի ՕԿՋ /1050/ (10000)`, `Խարբերդ ՕԿՋ /986/ (10000)` |
| `Hosted/Կոյուղու_ցանցի_ուրվագիծ` **Sewerage network** | outline; `Կոյուղացված_է_միացված_է_քաղաքային_ցանցին` (sewered **and** connected); `Չկոյուղացված_տարածքներ` (**unsewered areas**, polygon); `Կոյուղացված_է_միացված_չէ_քաղաքային_ցանցին` (sewered but **not** connected) | **n=370** | `paym_nshan`, `Տրամագիծ` (**pipe diameter**, e.g. `d600`) |
| `Hosted/Հեղեղատար_կոյուղու_ցանցի_ուրվագիծ` Storm sewer | — | **n=168** | `layer`, `paym_nshan` |
| `Hosted/Ստորգետնյա_ջրեր` **Groundwater** | layer id **16** | **n=168** | `layer` = depth class, e.g. `0-2մ խորություն` |
| `Hosted/N0_2մ_խորության_ստորգետնյա_ջրեր` Groundwater 0–2 m | — | n=22 | `field` |
| `Hosted/Ոռոգման_ջրի_հիմնական_աղբյուր` **Irrigation water source** | polyline | **n=31** | `layer`=`Ոռոգում`, `paym_nshan` |
| `Hosted/Ջրային_հողեր` Water lands | — | n=128 | `layer`, `անվանում_1` |
| `Hosted/Կոյուղագծեր` Sewer works | polyline | n=27 | `հասցե` (works description), `տեսակ` (`Կոյուղագիծ` / `Անձրևատար`), `երկար` (m), `community` (district) |
| `Hosted/Հրազդանի_կիրճ__Հատուկ_պահպանման_տարածք_` **Hrazdan gorge protected area** | — | n=3 | `անվանում` |
| `Hosted/Yerevan_Districts` **12 districts** | polygon | **n=12** | `settlement_name`, `settlement_type`, `community_code` (`01-001`…) |
| `Hosted/Սահման_Երևան` Yerevan boundary | — | n=3 | `layer` |
| `Hosted/Air_Pollution_2024_2025_Live` | — | **n=101,223** | live hourly sensor readings — not water, but proof the city runs live feeds |

**The three sewerage sub-layers are the standout.** Sewered-and-connected,
sewered-but-not-connected, and unsewered areas is a **service-gap dataset** —
it supports questions like "which parts of Yerevan are not on the sewer
network", which nothing currently in the project can answer.

> **Caveats, and they matter:**
> - **No licence or terms are published anywhere on the portal.** `access` is
>   `public` and the endpoints are open, but that is not the same as a grant of
>   reuse. Get this in writing from the municipality before publishing anything
>   derived from it.
> - These are **general-plan / master-plan schematic layers, not a live utility
>   asset register.** 36 water-supply items and 370 sewerage segments do not
>   describe every pipe in Yerevan. Label them as planning outlines.
> - `Yerevan_Districts` uses a **custom projection** — `ARM_PCS`, Krasovsky
>   1940, Transverse Mercator, central meridian 45°, false easting 8,500,000 —
>   so it needs reprojection. Most other layers are Web Mercator (3857).
> - Field names are Armenian; `f=geojson` returns 404 on this server, so use
>   `f=json` and convert.

### H. City level — AUA Acopian Center GIS (fully open)

`https://services5.arcgis.com/YuPcTyx6LZzHYYCO/arcgis/rest/services`

27 feature services, **all open, no token, `f=geojson` works.**

| Layer | n | Note |
|---|---|---|
| `Fountains` | **893 upstream / 892 retained** | Yerevan's *pulpulaks* — public drinking fountains, with `Lon`, `Lat`, `Altitude`; one upstream record has no usable geometry |
| `Valve` / `No_Valve` / `Nearest_to_Valve` | 113 / 780 / 779 | Fountain valve infrastructure |
| `Water_Fountain_with_Images`, `Fountain_Image_Points`, `Fountains_MainStreet`, `Fountains_Bak_shp` | 819 / 897 / 370 / 523 | Variants with photos |
| `Districts` | **12** | Yerevan's districts (Kentron, Arabkir, Shengavit, …) |
| `Yerevan_Buildings` | 134,115 | OSM-derived |
| `Land_Use` | 35,077 | OSM-derived |
| `WPA Sevan PPGIS` surveys | 530 | Lake Sevan participatory survey results |

The fountains are the only **point-level, city-scale water asset dataset** found
anywhere in this search, and they are genuinely open.

### I. Official aggregators (documents, not feeds)

- https://www.ecoportal.am/ — Ministry of Environment single access point; links to the cadastre, basin plans, indicators, maps
- http://seis-sevan.am/ — SEIS for Lake Sevan (responds, 437 B — near-empty)
- https://www.eu4waterdata.eu/en/where-we-work/armenia/data/open-data.html — EU4Environment Armenia data page
- https://armstat.am/en/?nid=12 — Statistical Committee. Site works even though the PxWeb API does not; water abstraction/use by basin, marz and NACE is published as documents

---

## Part 3 — Negative results

Re-confirmed from `HANDOFF.md`:

| Source | Result |
|---|---|
| `hydroweb.next.theia-land.fr` | Connection failure — unchanged |
| DAHITI | Live, still requires registration |

New this round:

| Source | Result |
|---|---|
| GRDC programmatic access | `portal.grdc.bafg.de/grdc/api/stations`, `stationbasins.geojson`, `grdc_stations_zip.html` all **404**. The portal is interactive-only, and GRDC data is released **for research purposes** with owner permission — a licensing problem, not just a technical one |
| UNESCO IHP-WINS | CKAN API live, **0 datasets matching "Armenia"** |
| `sustainable-caucasus.unepgrid.ch/download/<id>` | 404 — **use the WFS instead**, it works |
| REC Caucasus ArcGIS FeatureServer | `Invalid URL` (Armenian percent-encoding in the service path). The ArcGIS Hub CSV/GeoJSON exports on the same dataset are the workaround |
| RiverATLAS at `data.hydrosheds.org/file/atlas/RiverATLAS/RiverATLAS_v10_shp.zip` | 404 — path differs from the handoff's note that it is available |
| `data.opendata.am` q=`irrigation OR sewerage OR drinking` | 0 hits — no municipal supply/sewerage data in the catalogue |
| **Ministry of Environment ArcGIS org** (`orgId=r90twEYjoDRs9Sw7`) | **53 services listed publicly, none return data. The ArcGIS Online subscription is disabled.** Feature services answer `{"code":499,"message":"Token Required","messageCode":"SB_0005"}`; the item `/data` endpoint spells out the same condition: `{"code":403,"messageCode":"SB_0005","message":"Subscription is disabled, the item is not accessible"}`. Even the attached PDFs 403. Catalogue metadata survives because it lives on ArcGIS Online, not in the org's hosting. **Signing in will not help — the org's hosting is switched off, so this needs the ministry to reactivate or to hand over the data directly.** Full URL list in §J |
| Same content republished by REC Caucasus / GEORISK (`owner:seryozhakarapetyan01`) | Same 54 services, same token wall |
| `open-data-portal-of-armenia-mnp-am.hub.arcgis.com` | Site loads; `/data.json`, DCAT feeds 404; `/api/search/v1` returns 401 |
| **UN-Habitat YGI Data Hub** — "Armenia Land Use", "Armenia Major Rivers", "Armenia Urban Boundary", "Armenia Building Footprints" | **A trap. This is Armenia, Quindío, Colombia.** Verified extent `-75.72,4.49 → -75.63,4.57`. The DCAT feed is live and the layers are real, but they have nothing to do with the Republic of Armenia. Do not let a keyword search pull these in |
| `veolia.am` (Yerevan water utility) | Site live. Publishes **service-interruption notices**, legal acts and capital-works programmes as **web pages and documents** — no dataset, no API, no tariff or quality series |
| `yerevan.am` | No open-data or statistics section. Links out to `gis.yerevan.am`, which is the real source (§G) |
| `acopiancenter.am` | HTTP 403 to automated requests — but its GIS content is reachable via ArcGIS (§H) |
| GRDC programmatic access | see above — 404 across all endpoints |

**On the city-level question:** there is no published Yerevan water-supply
*dataset* in any catalogue. What exists is the municipality's own **GIS server**
(§G) and **AUA's fountain survey** (§H) — both open, both verified. Veolia Djur,
the actual operator, publishes nothing machine-readable.

---

## §J — Ministry of Environment URLs (for manual access attempts)

Org: **Ministry of Environment of the Republic of Armenia**, `orgId=r90twEYjoDRs9Sw7`, orgKey `mnp-am`.
Every endpoint below currently fails with `SB_0005` / *subscription disabled*.

Entry points:

- Hub site (EN): https://open-data-portal-of-armenia-mnp-am.hub.arcgis.com
- Hub site (HY): https://open-data-portal-of-the-forests-of-armenia-1-mnp-am.hub.arcgis.com
- Services directory (**this one does respond** — it lists all 53): https://services8.arcgis.com/r90twEYjoDRs9Sw7/arcgis/rest/services?f=json
- Forest Atlas of Armenia: https://www.arcgis.com/home/item.html?id=f3f6ebc03769493d8fba35b8eb7825c0

The 11 items relevant to water and administrative geography:

| Layer | Item page | Service |
|---|---|---|
| **Community Boundaries of Armenia** | [item](https://www.arcgis.com/home/item.html?id=35a5045049ca4e99b4b244b0ebd6d143) | `…/services/ՀՀ_համայնքային_սահմաններ_Community_Boundaries_of_Armenia/FeatureServer` |
| **Enlarged Communities** | [item](https://www.arcgis.com/home/item.html?id=baa36214dd014502ae56734d7d4ce485) | `…/services/Enlarged_Communities/FeatureServer` |
| **River network** | [item](https://www.arcgis.com/home/item.html?id=15618355cba24a9aa50bdeed7007942d) | `…/services/Գետային_ցանց_River_network/FeatureServer` |
| **Precipitations** | [item](https://www.arcgis.com/home/item.html?id=a48eb8a50c274952aa73696e15071918) | `…/services/Տեղումներ_Precipitations/FeatureServer` |
| **Temperature** | [item](https://www.arcgis.com/home/item.html?id=0bd6068268ed44f2a905e60bf7c24bfb) | `…/services/Ջերմաստիճան_Temperature/FeatureServer` |
| **Ramsar sites of Armenia** | [item](https://www.arcgis.com/home/item.html?id=1f6d234cff3d449c9c15e12300127c4a) | `…/services/ՀՀ_Ռամսարյան_տարածքներ_Ramsar_sites_of_Armenia/FeatureServer` |
| **Irrigated** | [item](https://www.arcgis.com/home/item.html?id=c434ba8f39a540d2a10bef3675772fc2) | `…/services/Irrigated/FeatureServer` |
| **Unirrigated** | [item](https://www.arcgis.com/home/item.html?id=cc8de4a2dce74f9e9cc8a0b8257c1402) | `…/services/Unirrigated/FeatureServer` |
| Climate zones | [item](https://www.arcgis.com/home/item.html?id=abac3f6569d94d2c8c753ccad6d8b8e2) | `…/services/Կլիմայական_գոտիներ_Climate_zones/FeatureServer` |
| Soil map of Armenia | [item](https://www.arcgis.com/home/item.html?id=359efb3dd3b4481388cde6cf0ba2959c) | `…/services/Հայաստանի_հողերի_քարտեզ_Soil_map_of_Armenia/FeatureServer` |
| Mines | [item](https://www.arcgis.com/home/item.html?id=9d880e30a786446b8867a4c5b5eab3c6) | `…/services/Mines/FeatureServer` |

Service prefix for the right-hand column: `https://services8.arcgis.com/r90twEYjoDRs9Sw7/arcgis/rest/services`

Query pattern once (if) access is restored:

```
<service>/FeatureServer/0/query?where=1%3D1&outFields=*&f=geojson
```

**Note:** `ՀՀ_համայնքային_սահմաններ_Community_Boundaries_of_Armenia` is the layer
that would give the project community-level geography — the join key the
cadastre permits are recorded against. It is the single most valuable locked
item. `gis.yerevan.am/server/rest/services/Hosted/Yerevan_Districts` (§G)
covers Yerevan only, and is open.

---

## Suggested next source work

1. **ERICA rivers and catchments** (§A) — the remaining GeoNode layers would
   add an independently checkable, connected river network and real catchment
   polygons. Keep them separate from the existing HydroRIVERS network until
   topology and identifiers have been cross-validated.
2. **Cadastre HPP page** (§D) — reuse the permit scraper pattern for a small,
   high-value legal/operational dataset.
3. **HydroBASINS** (§F) — promote real watershed polygons to selectable regions.
4. **Copernicus lake altimetry** (§E) — independently cross-check official
   Sevan levels once credentials are available.
5. **JRC surface water / HydroLAKES** (§F) — extent change, depth and volume;
   useful, but larger and less urgent than the evaluation work.
