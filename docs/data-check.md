# GPS and Vehicle Dataset — Day 1 Data Check

**Project:** TollTally Engineering Challenge  
**Date:** 2026-12-10  
**Status:** Awaiting local dataset analysis. **No statistics below are asserted as measured.**

## 1. Supplied inputs

From the engineering brief:

| File                       | Expected contents                                                        | Purpose                                             |
| -------------------------- | ------------------------------------------------------------------------ | --------------------------------------------------- |
| `vehicles.csv`             | Vehicle IDs, truck type and size/configuration                           | Vehicle identification and toll class configuration |
| Monthly `.parquet` file(s) | `vehicle_id`, UTC `timestamp`, `latitude`, `longitude` for many vehicles | GPS history used to construct trips                 |

Read the dataset's `README.md` before running imports; inspect actual column names/types before applying assumptions.

## 2. Dataset overview (fill from processing output)

| Metric                               | Observed value |
| ------------------------------------ | -------------- |
| Number of vehicle CSV input rows     | TODO           |
| Unique vehicle IDs in CSV            | TODO           |
| Number of GPS vehicle IDs            | TODO           |
| Vehicle IDs missing from vehicle CSV | TODO           |
| GPS records before cleaning          | TODO           |
| GPS records accepted after cleaning  | TODO           |
| Number of UTC calendar dates         | TODO           |
| Earliest GPS timestamp (UTC)         | TODO           |
| Latest GPS timestamp (UTC)           | TODO           |
| Exact duplicate vehicle rows         | TODO           |
| Conflicting vehicle IDs              | TODO           |
| Exact duplicate GPS points           | TODO           |
| Invalid/missing coordinates          | TODO           |
| Invalid timestamps                   | TODO           |
| Out-of-order timestamps              | TODO           |
| Suspicious GPS gaps                  | TODO           |
| Suspicious GPS jumps                 | TODO           |

## 3. Vehicle CSV checks

1. Parse CSV; check required `vehicle_id` and inspect available vehicle configuration columns.
2. Trim whitespace around fields that need it; preserve meaningful ID formatting.
3. Remove additional **exact duplicate rows** from the clean output, and report the original row numbers.
4. Flag records with the same vehicle ID but conflicting configurations; do not silently choose one.
5. Mark records invalid only when required data is absent or a supported schema constraint is violated.
6. Produce `valid`, `duplicate`, `conflict`, and `invalid` counts. Keep the issue report separate from the clean output.

**Observed vehicle issues:** TODO — inspect the real CSV and enter examples with row numbers (avoid exposing personal or confidential data in public reports).

## 4. GPS Parquet checks

| Check                                                           | Decision                                                         |
| --------------------------------------------------------------- | ---------------------------------------------------------------- |
| Missing vehicle ID                                              | Mark invalid; exclude from clean GPS output                      |
| Invalid/non-finite latitude or longitude                        | Mark invalid; exclude from clean output                          |
| Latitude outside `[-90, 90]` or longitude outside `[-180, 180]` | Mark invalid                                                     |
| Exact duplicate (`vehicle_id`, timestamp, latitude, longitude)  | Keep one, record duplicate count                                 |
| Out-of-order timestamps                                         | Record issue before sorting; sort per vehicle ascending          |
| Coordinate `(0, 0)`                                             | Flag for review, not automatically invalid on geographic grounds |
| Long reporting gap                                              | Flag as possible coverage gap; retain points                     |
| Implausible jump/speed                                          | Flag as possible GPS noise; do not silently discard              |
| Multiple vehicles mixed in one file                             | Group by `vehicle_id`                                            |
| Date segmentation                                               | Group by **UTC** calendar day                                    |

**Initial heuristic thresholds (not confirmed from the dataset):** GPS gap > 5 minutes; implied travel speed > 160 km/h. Review them after measuring the real sampling frequency and geographic context.

## 5. GPS reporting frequency

For each vehicle:

1. Sort timestamps.
2. Calculate intervals between consecutive distinct timestamps.
3. Report median and typical interval, plus large-gap count.
4. Compare a few vehicles to check whether sampling rate is consistent.

| Vehicle ID | GPS points | Typical interval | Largest gap | Notes |
| ---------- | ---------: | ---------------- | ----------- | ----- |
| TODO       |       TODO | TODO             | TODO        | TODO  |

**Overall finding:** TODO — determine whether sampling is roughly seconds, minutes, or variable. Do not claim an interval until calculated.

## 6. Grouping and preparation for trip processing

- Group records by vehicle ID and UTC day.
- Preserve a chronological sequence of locations for each vehicle.
- **Do not treat a UTC midnight boundary as necessarily ending a trip.** Consider adjacent days when the later trip splitter needs to preserve a continuous journey.
- The future trip-processing module will detect stops and handle ticket tolls without cutting between entry and exit.

## 7. Database import decision

The processing modules are database-independent. The database layer will later insert clean records into local MongoDB. Duplicate detection against records already in MongoDB must be handled separately using stable keys/indexes; the file processors only detect duplicates within their current input.

**Initial MongoDB collections:** `vehicles`, `gps_points`, `trips`, `tolls`, `api_responses`.

## 8. First TollGuru GPS Tracks API test

**Status:** TODO — API test not performed as part of this document.

| Field                        | Result                                      |
| ---------------------------- | ------------------------------------------- |
| Selected vehicle             | TODO                                        |
| UTC day                      | TODO                                        |
| CSV row count                | TODO                                        |
| Vehicle configuration sent   | TODO                                        |
| HTTP response code           | TODO                                        |
| Toll count                   | TODO                                        |
| Total toll cost and currency | TODO                                        |
| Returned route geometry      | TODO                                        |
| Full response saved at       | `results/first-api-response.json` (pending) |

## 9. Findings and decisions

- **Confirmed by assignment:** GPS data is supplied monthly in Parquet files containing all vehicles together; vehicle metadata comes from `vehicles.csv`.
- **Chosen processing approach:** Remove exact duplicates from clean output, preserve issue reports, retain suspicious GPS points with warnings until further evaluation.
- **Unknown until measured:** Dataset size, duplicate rates, timestamp representation, sampling frequency, geographic coverage and number of valid trips.
- **Next step:** Run processors, replace every `TODO` with actual measured results, and note any threshold changes.
