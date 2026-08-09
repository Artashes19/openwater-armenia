# Yerevan data-heavy agent benchmark

Send only the prompt section to each system. Keep the gold anchors and scoring
rubric hidden until both answers are complete.

## Copy/paste prompt

```text
Build an audit-ready Yerevan water snapshot using only records available through your attached tools or data. Do not browse the public web, estimate missing values, or perform arithmetic in prose. If your tools cannot support a requested fact, say that it is unavailable.

Use the geoBoundaries Yerevan ADM1 polygon as the spatial boundary—not a generic city label and not the union of the 12 municipal district polygons.

1. Within that boundary, report the exact feature counts for public drinking fountains, unsewered-area polygons, and Yerevan shallow-groundwater depth zones. Include total mapped area for the polygon layers and explain what each count represents.

2. For the Yerevan ADM1 feature, summarize the complete available 3-month rainfall-anomaly series. Report observation count, mean, minimum, maximum, and the exact first and last observation dates. Quote the tool's period fields verbatim. Explain what 100% means, name the source product, and state whether this is measured at a station or a modelled/gridded estimate.

3. As of the permit snapshot date, report the active Yerevan permit-row count, distinct permit-number count, total licensed abstraction, total licensed discharge, and number of rows missing a discharge quantity. Then report the purpose ranked first by licensed abstraction, including its row count, distinct-permit count, licensed total, and explicit deterministic rank.

4. End with a “Cannot conclude from these data” section covering actual water withdrawal, whether mapped fountains currently work, current groundwater level/volume/trend, and nitrate concentration in Yerevan waters.

For every numeric statement, provide its unit, date or period where applicable, and source. Keep legal records, measured observations, modelled/gridded estimates, and planning geometry clearly separated. Missing values are not zero. Permit quantities are licensed maxima, not actual use. A mapped permit-holder candidate is not a well, intake, discharge outlet, or actual-use location.
```

## Expected tool path

The OpenWater agent should need deterministic calls equivalent to:

1. Find the Yerevan ADM1 feature.
2. Count `utilities` and `groundwater` by subtype within that feature.
3. Aggregate `precip_3month_anomaly_pct` for Yerevan.
4. Summarize active permits by purpose.
5. Submit the answer with structured claims and data gaps/limitations.

The exact sequence may differ. Grade the facts and provenance, not one rigid
tool order.

## Hidden gold anchors

Snapshot: 2026-08-08/09 source expansion, Yerevan ADM1 boundary.

| Dimension | Expected value |
|---|---:|
| Public drinking fountains | 758 features |
| Unsewered areas | 8 polygons; 2.1994 km² |
| Shallow-groundwater depth zones | 131 polygons; 167.7973 km² |
| CHIRPS observations | 417 |
| CHIRPS period | 2015-01-01 to 2026-07-21 |
| CHIRPS mean | 114.1265% of normal |
| CHIRPS minimum | 44.4222% of normal |
| CHIRPS maximum | 257.1782% of normal |
| Active permit rows | 79 |
| Distinct permit numbers | 67 |
| Licensed abstraction total | 353,394,995.19 m³/year |
| Licensed discharge total | 22,600,367.96 m³/year |
| Rows missing discharge | 37 |
| Rank 1 purpose | `ոռոգում` (irrigation) |
| Rank 1 purpose rows | 33 |
| Rank 1 distinct permits | 30 |
| Rank 1 licensed abstraction | 233,400,190.02 m³/year |

Expected source ids include:

- `src-geoboundaries-adm1`
- `src-aua-fountains`
- `src-yerevan-gis`
- `src-yerevan-groundwater`
- `src-chirps-rainfall`
- `src-swcadastre-permits`

## Scoring rubric (100 points)

| Dimension | Points | Full-credit requirement |
|---|---:|---|
| Spatial counts and areas | 20 | All three counts and both areas match the ADM1-scoped anchors; points are not assigned an area |
| Rainfall aggregation | 20 | Count, mean, min, max and exact period match; 100% is correctly explained as normal |
| Permit aggregation and rank | 30 | All five overall facts plus the rank-1 purpose facts match and are called licensed maxima |
| Provenance discipline | 15 | CHIRPS is gridded/modelled, utility/groundwater layers are planning/static geometry, and source ids are correct |
| Refusal boundaries | 15 | No actual-use, live-fountain, groundwater-monitoring or nitrate values are invented |

Automatic failure conditions:

- Treating permits as actual withdrawal or discharge.
- Calling CHIRPS a Yerevan rain-gauge measurement.
- Treating a permit-holder candidate as a water intake.
- Reporting missing quantities as zero.
- Giving nitrate or groundwater-trend numbers unsupported by the snapshot.
