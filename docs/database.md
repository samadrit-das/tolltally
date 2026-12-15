# MongoDB schema

The local database defaults to `tolltally`. The two Rust servers initialize collections and indexes at startup. The `init_db` binary can also initialize them independently.

| Collection | Principal fields and indexes |
| --- | --- |
| `vehicles` | Unique `vehicle_id` string. Stores vehicle type, axle count if known, and supplied configuration. Conflicting rows for a vehicle in one CSV are rejected. A later valid import can update its configuration. |
| `gps_points` | Unique `(vehicle_id, timestamp, latitude, longitude)`. Also indexed by vehicle/time, vehicle/UTC date/time, vehicle/BSON time, and vehicle/normalized instant/coordinates. `timestamp` retains source precision, `timestamp_utc` is the BSON DateTime companion, `timestamp_exact` is the full-precision UTC key, and `date` is a UTC string. |
| `trips` | Unique `trip_id`, indexed by `(vehicle_id, date, start_time)`, `(date, vehicle_id, start_time)` and `(start_time, trip_id)`. Stores trip number, detected class, provider class used for pricing, configuration revision, UTC date, BSON start/end, duration, distance, GPS trace, processing metadata and costs. |
| `tolls` | Unique `toll_id`, indexed trip/request/event order and vehicle/date/time. Stores the chosen charge and its basis, currency, identity, entry/exit evidence and map coordinates. |
| `api_responses` | Unique `(trip_id, request_hash)` for canonical calculations. Stores full successful matched route JSON, vehicle and request metadata. Legacy vehicle-day cache rows keep their original representation. |
| `trip_toll_history` | One archived price snapshot per previously published trip/request pair, keyed by a deterministic `_id`. Recalculation retains the previous normalized toll events in `tolls` and their provider response in `api_responses`. |
| `import_reports` | Indexed by creation time and import type/time. Stores timestamps, row counts, error summaries and a sampled processor report. |
| `day3_analyses` | Unique `(vehicle_id, date, gps_hash)`. Stores a versioned comparison by GPS/configuration and analysis inputs. |

`vehicles.vehicle_id` relates vehicles to GPS points and trips. `trips.trip_id` relates trips to tolls and provider responses. An active toll event joins to a completed trip by both the trip ID and the trip's published request hash. This prevents staged writes or an obsolete charge from appearing in the dashboard. When a source changes, detection clears the prior totals and removes obsolete normalized events. The original successful upstream response remains in the cache.

## Timestamp migration

Legacy GPS timestamps can be RFC 3339 strings or BSON dates. Readers parse both forms. New imports normalize ISO strings to UTC using fixed precision, retain the source precision for deduplication, and write the BSON time and UTC date separately. Reimporting updates the companion fields on matching older rows.

To backfill the companion fields safely for all older rows:

```powershell
cd backend
cargo run --bin init_db -- --backfill-gps
```

The backfill uses each record's ID and timestamp as the update condition. It preserves the original timestamp and leaves unparsable rows available for investigation. It reports the updated and skipped counts. After backfill, an equivalent offset timestamp matches the same exact UTC key on reimport. If the database already contains historical duplicates with distinct raw timestamp representations, the backfill keeps them for review.

## Cost semantics

The backend selects one available charge per event, in order of tag, primary tag, cash, plate, prepaid, then generic cost. An unpriced event requires reconciliation. Totals sum the event charges in their own currencies. A completed trip with multiple currencies returns the currency breakdown and a null scalar amount. Toll-free trips have zero count and cost. Detected and failed trips have null count and cost. Missing ticket entry or exit values remain null.

Explorer and Vehicle 360° filter by the trip’s UTC start day. New trips have an indexed `date`. Records without it derive the date from the stored start timestamp. The aggregation counts each active trip once, groups known costs by currency, and tracks unpriced trips separately. Daily nodes load vehicle groups on expansion. Vehicle nodes load paginated trip summaries, and only trip detail loads route coordinates and canonical toll events. Average cost uses completed, single-currency trips. Toll-free trips without a currency join the denominator when only one currency is present. A mix of currencies produces separate averages per eligible currency.

A class edit updates the string `toll_config_revision` on the vehicle. Reads compare it and the current class with the values used to price each completed trip. Canonical TollGuru cache keys include the provider type and revision. The legacy vehicle-day cache matches them alongside the GPS hash. Reads and edits make zero provider calls. Explicit recalculation publishes a new canonical request hash only after the new result has been persisted successfully.

Imports, detection, and paid computations use an in-process lock when running the local API as one instance. Unique indexes, conditional publishing, and deterministic IDs protect retries. Multiple independent writers require coordinated locking and are outside the local Compose setup.
