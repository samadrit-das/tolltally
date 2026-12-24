# GPS and Vehicle Dataset — Day 1 Data Check

**Project** TollTally Engineering Challenge

**Status** Completed from the local vehicle CSV, four monthly GPS Parquet files, and archived TollGuru evidence.

## 1. Supplied inputs

The vehicle CSV supplies truck configuration. All four Parquet files contain mixed vehicle IDs with the same schema. `vehicle_id` is a string, `timestamp` is a UTC timestamp at millisecond precision, and `latitude` and `longitude` are doubles.

| GPS input | Raw rows | Vehicles present | UTC date coverage |
| --- | ---: | ---: | --- |
| `gps_2026-09.parquet` | 7,064,401 | 71 | Sep 3–30 |
| `gps_2026-10.parquet` | 7,852,305 | 66 | Oct 1–31 |
| `gps_2026-11.parquet` | 6,483,407 | 63 | Nov 1–30 |
| `gps_2026-12.parquet` | 505,005 | 52 | Dec 1–3 |

All dates are in 2026. The September–November files were in the local downloads, and the December file is in `data/`. The raw December GPS continues until 00:43:33 UTC on December 3. The reporting window requested for the fleet ends on December 2.

## 2. Dataset overview

| Metric | Observed value |
| --- | ---: |
| Vehicle CSV input rows | 71 |
| Unique valid vehicle IDs in CSV | 71 |
| Unique vehicle IDs in GPS | 71 |
| GPS vehicle IDs missing from the vehicle CSV | 0 |
| Configured vehicles without GPS | 0 |
| Raw GPS rows | 21,905,118 |
| Accepted GPS rows after validation and deduplication | 21,905,118 |
| UTC calendar dates with GPS | 92 |
| Earliest GPS timestamp | `2026-09-03T00:00:00Z` |
| Latest GPS timestamp | `2026-12-03T00:43:33Z` |
| Exact duplicate vehicle rows | 0 |
| Conflicting vehicle IDs | 0 |
| Invalid vehicle rows | 0 |
| GPS rows missing a vehicle ID | 0 |
| Exact duplicate GPS points | 0 |
| Invalid or missing GPS coordinates | 0 |
| GPS rows with either coordinate equal to zero | 0 |
| Missing or invalid GPS timestamps | 0 |
| GPS timestamps that went backwards within a vehicle's source-file order | 0 |
| GPS gaps longer than five minutes | 497,849 |
| GPS legs with implied speed above 160 km/h | 599 |

The vehicle figures come from the repository's CSV processor. Parquet schemas and row counts were checked with PyArrow. The GPS audit scanned the four files locally with DuckDB and measured exact duplicates across the full input. Its accepted-point count is for import validation, before any trip-engine filtering. [Vehicle processor](../backend/processors/vehicles_processor.py) · [GPS processor](../backend/processors/gps_processor.py)

## 3. Vehicle CSV checks

The processor accepted all 71 rows. The file contains **39 `3AxlesTruck`** and **32 `5AxlesTruck`** records. The `height`, `weight`, and `length` fields are zero for every record, beginning on line 2. Those fields provide no usable dimensions for this sample. The truck type still supplies the axle class.

## 4. GPS Parquet checks

The audit excluded missing vehicle IDs, invalid timestamps, non-finite or out-of-range coordinates, and zero coordinates. It kept the first occurrence of each exact `(vehicle_id, timestamp, latitude, longitude)` tuple. It checked source order per vehicle within each file before sorting.

Gap and speed counts compare consecutive accepted observations per vehicle across the four files, including between months. The speed check uses straight-line distance and positive elapsed time. Both checks flag records for review and keep those points eligible for import. A gap over five minutes is a coverage flag. Trip detection applies its own stop criteria. [Trip detection contract](api.md#detection-and-calculation)

## 5. GPS reporting frequency

Median intervals use consecutive distinct timestamps. Vehicle suffixes identify the sampled records without publishing full IDs in this table.

| Vehicle suffix | Accepted GPS points | Median interval | Largest gap | Gaps over 5 min |
| --- | ---: | ---: | --- | ---: |
| 6953 | 621,790 | 6 s | 16 h 33 m 19 s | 5,047 |
| 7338 | 335,298 | 6 s | 3 d 13 h 50 m 7 s | 4,980 |
| 9333 | 51 | 6 s | 21 h 24 m 57 s | 3 |
| 3844 | 113,938 | 6 s | 68 d 3 h 5 m 2 s | 2,529 |

Across the 71 vehicles, the per-vehicle median ranged from **5 seconds to 301 seconds**. Short intervals while a tracker is reporting can coexist with long gaps in the same vehicle's history.

## 6. Grouping and preparation for trip processing

Group observations by vehicle and sort chronologically. Use UTC calendar days for reporting. Preserve adjacent days during trip detection so a journey crossing midnight can keep its original endpoints. Use verified ticket entry and exit evidence to protect a trip boundary when available. [Trip detection contract](api.md#detection-and-calculation)

## 7. Database import decision

The Python processors validate and normalize the inputs. MongoDB enforces stable keys on import so repeated uploads can be deduplicated against stored records. The core collections are `vehicles`, `gps_points`, `trips`, `tolls`, and `api_responses`. [Database schema](database.md)

## 8. First TollGuru GPS Tracks API test

The Day 1 notes record HTTP **400** with `UNSUPPORTED_MAP_PROVIDER`, followed by HTTP **500** with `ROUTING_ERROR` during GPS route processing. The exact request, input row count, and a successful response from that first test are unavailable in the retained materials. Offline diagnostics found stationary stretches and long gaps in the December sample, but the failure's cause remains unverified. [Day 1 update](../updates/day-1.md#5-api-testing-and-debugging--in-progress) · [Offline trace diagnostics](accuracy.md#offline-trace-diagnostics-for-921744111967402-on-2026-12-02)

A later successful response was verified in the local `tolltally.api_responses.json` export. Its body provides the following evidence.

| Field | Archived result |
| --- | --- |
| Departure time | `2026-12-01T19:29:01Z` |
| Vehicle class returned | `5AxlesTruck` |
| Provider body status | `OK` |
| Toll events | 1 |
| Tag total and provider minimum | USD 6.50 each |
| Route geometry | Encoded polyline present |
| Original vehicle ID, request row count, and HTTP status | Unavailable in this response-only export |

## 9. Findings and decisions

All 71 configured trucks appear in the raw GPS. The input checks accepted all 21,905,118 points, but the gap and speed counts show why accepted rows alone are an incomplete measure of route coverage. Keep validation and trip heuristics separate, and use saved provider responses when investigating a pricing difference.
