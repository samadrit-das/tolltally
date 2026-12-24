# TollTally API

Base URL `http://localhost:8080`. The dashboard and download routes below also accept the `/api` prefix. Request and response data use JSON except multipart uploads and CSV downloads. Vehicle IDs are strings. Dates use `YYYY-MM-DD` in UTC, and interval filters include both days. Timestamps use RFC 3339 UTC. Coordinates are `[longitude, latitude]`.

## Endpoints

| Method and path | Query or body | MongoDB collections | Verification |
| --- | --- | --- | --- |
| `POST /api/import/vehicles` | JSON `file_path`, optional `batch_size`, `vehicle_id` | `vehicles`, `import_reports` | Smoke passed · server-path CSV and duplicate import |
| `POST /api/import/gps` | Same JSON fields, Parquet path | `gps_points`, `import_reports` | Smoke passed · Parquet, legacy timestamps, repository sample |
| `POST /api/import/upload/vehicles` | Multipart `file` with CSV content. Aliases `/imports/vehicles`, `/api/imports/vehicles` | `vehicles`, `import_reports` | Smoke passed · multipart and path validation |
| `POST /api/import/upload/gps` | Multipart `file` with Parquet content. Aliases `/imports/gps`, `/api/imports/gps` | `gps_points`, `import_reports` | Smoke passed · multipart and invalid content |
| `GET /api/import/reports` | `page`, `limit`, `sort`. Aliases `/imports`, `/api/imports` | `import_reports` | Smoke passed · persisted results |
| `POST /api/trips/detect` | JSON `vehicles`, optional `date`, `min_trip_km`, `protected_intervals` | `vehicles`, `gps_points`, `trips` | Smoke passed · persistence, replay, and changed GPS |
| `POST /api/trips/toll-aware` | JSON `vehicle_id`, required `max_calls` (1–100) | `trips`, `tolls`, `ticket_window_cache`, `ticket_split_state` | Prices saved GPS parts and publishes repaired trips atomically on a MongoDB replica set |
| `POST /api/tolls/process` | JSON `vehicles`, optional `date`, `max_calls` | `trips`, `vehicles`, `api_responses`, `tolls` | Smoke passed · upstream failures, retries, caching, and write recovery |
| `POST /api/tollguru/calculate` | Legacy vehicle-day JSON `vehicles`, optional `date`, `max_calls` | `vehicles`, `gps_points`, `api_responses` | Smoke passed · legacy request and cache |
| `GET /api/day3/analyze` | `vehicle`, optional `date`, `retry=true` | `vehicles`, `gps_points`, `trips`, `day3_analyses`, optional `tolltally_baselines` | Smoke passed · all strategies, fallback date and incomplete results |
| `GET /summary` | `vehicle`, `from`, `to` | `trips`, `vehicles`, `tolls` | Smoke passed · date filters and currency totals |
| `GET /summary/headlines` | `from`, `to` | `trips`, `vehicles`, `tolls` | Shared selected-payment toll spend and trip count for the Dashboard, Trips, and Transactions |
| `GET /summary/latest-date` | None | `trips` | Latest UTC trip start date for reporting presets |
| `GET /vehicles` | `vehicle`, `from`, `to` | `vehicles`, `gps_points`, `trips` | Smoke passed · configured vehicles |
| `GET /vehicles/{id}` | `from`, `to` | `vehicles`, `gps_points`, `trips` | Smoke passed · GPS and cost statistics |
| `PATCH /vehicles/{id}` | JSON configuration fields | `vehicles` | Updates an existing vehicle |
| `GET /vehicles/{id}/trips` | `from`, `to`, `status`, `page`, `limit`, `sort` | `trips` | Smoke passed · vehicle filter and pagination |
| `GET /api/vehicles/{id}/overview` | Optional `from`, `to` | `vehicles`, `gps_points`, `trips` | Configuration, metrics and active travel dates |
| `GET /api/toll-explorer/by-date` | Required `from`, `to`, optional `page`, `limit` | `trips` | Daily rollups |
| `GET /api/toll-explorer/by-vehicle` | Required `vehicle_id`, optional `from`, `to`, `page`, `limit` | `trips` | Daily rollups for one vehicle |
| `GET /api/toll-explorer/dates/{date}/vehicles` | `page`, `limit` | `trips`, `vehicles` | Vehicle rollups for one UTC day |
| `POST /api/trips/{id}/recalculate` | Trip ID, optional `cache_only=true` | `vehicles`, `trips`, `tolls`, `api_responses` | Up to three paid requests, including retries. Cache-only mode makes zero provider calls and returns `409` on a miss. |
| `GET /trips` | `vehicle`, `from`, `to`, `status`, `page`, `limit`, `sort` | `trips` | Smoke passed · UTC date and status filters |
| `GET /trips/{id}` | Trip ID in path | `trips`, `tolls` | Smoke passed · geometry, tolls and missing resource |
| `PATCH /api/trips/{id}/bookmark` | JSON `bookmarked` boolean | `trips` | Save or remove a shared local trip bookmark |
| `GET /tolls` | `vehicle`, `from`, `to`, `page`, `limit`, `sort` | `tolls`, `trips` | Smoke passed · pagination and canonical tolls |
| `GET /tolls/{id}` | Toll ID in path | `tolls`, `trips` | Smoke passed · toll details and obsolete toll lookup |
| `GET /api/processing/status` | No parameters. Also `/processing/status` | `trips` | Smoke passed · persisted progress |
| `GET /exports/trips` | `vehicle`, `from`, `to` | `trips` | Smoke passed · deterministic canonical CSV |
| `GET /exports/tolls` | `vehicle`, `from`, `to` | `tolls`, `trips` | Smoke passed · deterministic canonical CSV |
| `GET /exports/daily-summary` | `vehicle`, `from`, `to` | `trips` | Smoke passed · deterministic canonical CSV |

## Errors

```json
{"error":{"code":"NOT_FOUND","message":"Trip does not exist","details":null}}
```

| HTTP status | Meaning |
| --- | --- |
| 400 | Invalid path, date, pagination, or request parameters |
| 404 | Resource is missing or no longer canonical |
| 409 | An import, detection, or paid calculation already owns the processing lock |
| 413 | Upload or analysis exceeds its size limit |
| 415 | Unsupported request content type |
| 422 | File content or parsed request data is invalid |
| 500 | Application or storage operation failed |
| 502 / 504 | Day 3 worker failed or timed out before it returned a result |

Batch processing routes return HTTP 200 after processing a batch and report per-vehicle, per-trip, or per-segment failures in their output. For example, an upstream HTTP 429 appears as `error.code = RATE_LIMIT` for the affected trip and stops further upstream calls for the batch.

GPS imports use temporary disk storage to sort and deduplicate points and write one MongoDB batch at a time. Automatic detection starts after those writes settle and processes one vehicle at a time. Each vehicle's trip updates and reconciliation run in order. Toll processing uses a rolling queue for independent trips and legacy vehicle-day groups. A worker takes the next item as soon as it finishes. Set `TOLLTALLY_TOLL_WORKERS` to adjust the per-job limit from 1 to 16 (default 5), within your provider quota. Request budgets are shared across workers, including retries. Background toll jobs check and price different vehicles concurrently within the worker limit. Each vehicle's ticket boundaries are checked in order before that vehicle is priced. A single-vehicle job can use the worker slots for trip pricing once its boundary check finishes. Jobs checkpoint completed checks and save each trip result as it finishes.

## Imports and reports

Example server-side request body `{"file_path":"../data/vehicles.csv","batch_size":500}`. Paths must resolve inside `IMPORT_DIR`. Optional `vehicle_id` imports a single vehicle. The local API accepts one GPS Parquet file up to 500 MiB or one vehicle CSV up to 64 MiB per multipart request. The API streams the upload to `UPLOAD_DIR` or the system temporary directory, so that directory needs enough free disk space for the file. The server validates the extension and identifies the format before passing the file to the processor. An import can partially persist a batch before a later processing or database failure. Use the import ID to check its stored report.

```json
{
  "report_id":"675000000000000000000001", "import_id":"675000000000000000000001",
  "import_type":"vehicles", "file":"vehicles.csv", "file_path":"vehicles.csv",
  "status":"completed", "started_at":"2026-12-02T10:00:00Z", "completed_at":"2026-12-02T10:00:02Z",
  "total_records":2, "processed":2, "inserted":2, "updated":0, "already_present":0,
  "rejected":0, "duplicates":0, "write_errors":0, "batches":1,
  "preprocessing_report":{"stats":{"total_input_rows":2},"issues":{}}, "error":null
}
```

`GET /api/import/reports` returns these records in the paginated response below. Status values include `processing`, `completed`, `completed_with_warnings`, `partial`, and `failed`. `duplicates` includes file duplicates and already stored rows. Legacy reports may omit newer fields.

## Detection and calculation

Detection request example:

```json
{"vehicles":"921744111967402,900727225836562","date":"2026-12-02","min_trip_km":1.0,"protected_intervals":[]}
```

Supply 1–50 vehicle IDs. Use `date` for one UTC date, `from` and `to` for an inclusive UTC date range, or omit all three for a full-history result. Detection segments the same continuous vehicle trace before selecting intersecting trips. A trip retains its original endpoints, and its UTC start day owns the trip for reporting and reconciliation. A later day can return that same trip ID. An older next-day fragment is retired across the boundary only when its GPS observations are an exact subset of the replacement trace. Transaction exports use each toll event's own UTC timestamp when available.

A protected interval is an object with `vehicle_id`, RFC 3339 `start`, and RFC 3339 `end`, backed by verified ticket entry and exit evidence. Detection normalizes observation times to UTC, sorts them, and uses a 75 m stop radius with a 15-minute dwell threshold across all vehicle classes. GPS silence can also provide stop evidence. Detection recovers small fragments when possible. A standalone fragment requires at least two observations and 100 m of movement. Unpriceable fragments appear in `skipped_segments` and in the detection manifest. Length cuts use safe stops, and a trace that has no safe cut can exceed 24 hours. The legacy `recover_verified_ticket_segments` flag remains accepted since recovery now applies by default.

Toll processing can price a short GPS bridge across an eligible boundary using the same provider settings, request cache, and call budget as trip pricing. A verified crossing allows the earlier and later traces to be priced together. The earlier trip ID is preserved, and the later trip becomes superseded when the new minimum is available. The per-vehicle `trip_split_manifests` record tracks detection decisions, recovered or unpriceable fragments, bridge calls, and published merges.

```json
{
  "total_trips_detected":1,"total_trips_saved":1,"total_inserted":1,
  "total_updated":0,"total_skipped":0,"total_superseded":0,
  "vehicles":[{"vehicle_id":"921744111967402","status":"completed","trips_detected":1,"trips_saved":1,
    "inserted":1,"updated":0,"skipped":0,"superseded":0,"threshold_minutes":15,
    "trip_ids":["example_trip"],"details":"14 raw GPS points, 1 valid trips, 0 skipped segments"}]
}
```

Toll processing request example `{"vehicles":"921744111967402","date":"2026-12-02","max_calls":10}`. This route also accepts `"vehicles":"all"`. The budget applies to upstream attempts including retries, defaults to 10 and is capped at 100. `max_calls: 0` permits cache-only normalization and defers cache misses. Cached responses consume zero calls. Existing completed trips keep their published results if a recalculation fails.

```json
{"api_calls":1,"results":[{"trip_id":"example_trip","status":"completed","cached":false,"toll_count":3}]}
```

A failed result has `status: "failed"`, `error: {code, message}`, and `failure_persisted`. Use `GET /trips/{id}` for the committed toll cost and route.

Trip responses and trip CSV exports expose `minimum_toll_cost`, `maximum_toll_cost`, `express_lane_toll`, `minimum_with_express`, `maximum_with_express`, `currency`, `pricing_complete`, `pricing_source`, and `pricing_status`. Minimum and maximum use their corresponding route prices. Combined prices prefer explicit provider totals and otherwise require both the corresponding base price and express price. Unknown prices are null or blank in CSV. Confirmed toll-free journeys report zeros. The legacy `toll_cost` field remains the selected payment-method charge. A toll with no charge on the selected method has `charge: null` and `pricing_status: "unknown"`, even when the route total is known. The dashboard summary, Toll Explorer, and vehicle overview include `pricing_scenarios` with separate known subtotals by currency and known/unknown trip counts for each basis. Scenario rollups include completed trips only.

The legacy calculation endpoint accepts the same selection, defaults to a one-call budget and keeps its vehicle/day response format, for example `{"api_calls":1,"results":[{"vehicle_id":"921744111967402","date":"2026-12-02","status":"completed","details":"Saved TollGuru response with 3 top-level fields"}]}`.

## Day 3

`GET /api/day3/analyze?vehicle=921744111967402&date=2026-12-02` compares `whole_day`, `day2`, and `thirty_min`. Omit the date to select the latest UTC day with enough points. Reuse a stored analysis by default, or pass `retry=true` to call the provider again. Each mode includes a `summary` and its per-segment results. A summary and comparison excerpt:

```json
{
  "date":"2026-12-02","detected_trips":1,"day2_source":"stored_trips","cached":false,
  "modes":{"day2":{"summary":{"status":"incomplete","segments":1,"successful_segments":0,
    "failed_segments":1,"toll_count":null,"toll_cost":null,"currency":null,
    "errors":[{"segment":1,"error":"HTTP 500: ROUTING_ERROR"}]},"segments":[]}},
  "daily_comparison":{"day2_minus_whole_day":{"status":"incomplete","toll_count_difference":null,"toll_cost_difference":null}}
}
```

The full response includes both deltas, ticket evidence, GPS quality and any available diagnostic CSV paths.

## Dashboard reads

Dashboard, Trips, and Transactions use the same trip-based headline total for the selected date range. The total sums the published selected-payment price once per trip and currency. Transaction rows show individual event charges, which can differ in date or pricing coverage from the trip total. Express price scenarios remain available in trip details.

Trip responses can show a nearby place matched locally to the GPS endpoint, within 25 km. The included place list covers the United States, Canada, and Mexico. Coordinates remain available when a nearby place is unavailable. The place index is adapted from [GeoNames](https://www.geonames.org/export/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

**Summary.** `GET /summary?from=2026-12-01&to=2026-12-10`. Counts and daily costs use the trip start date. Recent tolls use their event date, falling back to trip date if the event date is unavailable. An unfiltered summary counts all configured vehicles. A filtered summary counts vehicles with matching trips.

```json
{"total_toll_cost":8.25,"total_tolls":3,"total_trips":1,"total_vehicles":1,"currency":"USD",
 "totals_by_currency":[{"currency":"USD","cost":8.25}],"cost_by_vehicle":[{"vehicle_id":"921744111967402","currency":"USD","cost":8.25}],
 "daily_cost_trend":[{"date":"2026-12-02","currency":"USD","cost":8.25}],"recent_trips":[],"recent_tolls":[]}
```

**Vehicles.** `GET /vehicles` returns an array. `GET /vehicles/{id}` returns one object. Stored configuration fields are returned along with counts and costs. The latest GPS timestamp is all-time.

```json
{"vehicle_id":"921744111967402","vehicle_type":"5AxlesTruck","axle_count":5,
 "trip_count":1,"toll_count":3,"total_toll_cost":8.25,"latest_gps_timestamp":"2026-12-02T10:13:00.000Z",
 "currency":"USD","totals_by_currency":[{"currency":"USD","cost":8.25}]}
```

`GET /vehicles?configuration=true` returns lightweight records for the fleet picker. `GET /vehicles/{id}?configuration=true` returns the normalized configuration and latest GPS activity. `PATCH /vehicles/{id}` accepts `vehicle_type`, `axle_count` (alias `axles`), `name`, `license_plate`, and `description`. Plate and description can be edited when the corresponding fields exist on the vehicle. Names must contain 1–120 characters after trimming. Plates accept up to 32 characters and descriptions up to 1,000. Unknown or null fields are rejected. IDs are immutable strings. Allowed type/axle pairs are `2AxlesAuto`/2, `2AxlesTruck`/2, `3AxlesTruck`/3, and `5AxlesTruck`/5. The class establishes the axle count if that count is omitted. An inconsistent pair returns HTTP 400.

For `PATCH /vehicles/00905418743926523` with `{"vehicle_type":"5AxlesTruck","axle_count":5}`, an example response is

```json
{"vehicle_id":"00905418743926523","name":"Depot hauler","vehicle_type":"5AxlesTruck",
 "tollguru_type":"5AxlesTruck","axle_count":5,"updated_at":"2026-12-13T11:00:00.000Z"}
```

**Explorer and Vehicle 360°.** `from` and `to` are inclusive UTC dates. The time window starts at midnight UTC on `from` and ends just before midnight UTC after `to`. A trip is grouped under its start day even if it finishes on the following day. By-vehicle and overview requests can omit both dates for all dated trips. An overview returns `{vehicle, metrics, active_dates}`. The date and vehicle rollup endpoints return `{items, page, limit, total}`. To open a vehicle node, call `GET /vehicles/{id}/trips?from=…&to=…` with the selected date in both fields. Example date response

```json
{"items":[{"date":"2026-12-01","metrics":{"trip_count":3,"distance_km":155.0,"toll_count":2,
 "vehicle_count":2,"unpriced_trips":0,"currency_neutral_zero_trips":1,
 "totals_by_currency":[{"currency":"CAD","cost":3.0},{"currency":"USD","cost":10.0}],
 "average_costs":[{"currency":"CAD","cost":3.0,"trip_count":1},{"currency":"USD","cost":10.0,"trip_count":1}]}}],
 "page":1,"limit":15,"total":1}
```

Each date-vehicle item has `{vehicle_id, vehicle, metrics}`. `vehicle_count` is populated for date rollups. Superseded trips are excluded. `unpriced_trips` counts failed, pending, or otherwise incomplete pricing. `toll_count` is the count recorded on completed trips. Currency-neutral toll-free trips report zero and never introduce a currency into an aggregate.

**Trips and tolls.** Trips, tolls and reports use 1-based `page` (default 1) and `limit` (default 50, maximum 200). The timestamp sort defaults to descending, with a stable identifier tie-break. Pass `sort=asc` for earliest first. `vehicleId` and `pageSize` are accepted as aliases. Trip filters accept `status=detected|completed|failed`. Trip date filters use start date. Toll date filters use event date with trip date as a fallback.

```json
{"items":[{"trip_id":"example_trip","vehicle_id":"921744111967402","status":"completed",
  "start_time":"2026-12-02T10:00:00.000Z","end_time":"2026-12-02T10:13:00.000Z",
  "duration_seconds":780,"distance_km":2.17,"toll_count":3,"toll_cost":8.25,"currency":"USD"}],
 "page":1,"limit":50,"total":1}
```

`GET /trips/{id}` returns the trip with `route_geometry` as a GeoJSON LineString, its endpoints, GPS quality, currency breakdown and tolls. Geometry comes from stored GeoJSON, then the trip GPS CSV, then GPS points in the trip's recorded time window. With fewer than two usable points the geometry is null. `route.polyline` is also returned when present. The map uses the LineString and event coordinates. Trip rows expose `toll_pricing_stale` and `priced_vehicle_type` when available. `toll_price_range` is populated when at least two comparable payment methods cover every toll in the same currency. Per-event `payment_rates` only include amounts in the event’s currency, and the raw provider response stays in MongoDB. A toll detail, trip toll entry, or item from `GET /tolls` has this shape:

```json
{"toll_id":"example_toll","trip_id":"example_trip","vehicle_id":"921744111967402","toll_name":"Exit",
 "road":"Turnpike","toll_type":"ticket","timestamp":"2026-12-02T10:13:00.000Z","charge":3.0,
 "charge_basis":"cashCost","currency":"USD","coordinates":[-87.75,41.67],"entry_name":"Entry",
 "exit_name":"Exit","entry_time":"2026-12-02T10:00:00.000Z","exit_time":"2026-12-02T10:13:00.000Z",
 "entry_coordinates":null,"exit_coordinates":[-87.75,41.67]}
```

Unaffiliated payment options are not added together. A completed mixed-currency trip or aggregate has null scalar cost and currency. Read the currency breakdown. A failed or detected trip has null toll count and cost, while a completed toll-free trip has numeric zeros.

Pass `charged=true` to trip lists or trip CSV exports to select completed trips with a positive scalar cost or a positive amount in any stored currency. Pass `bookmarked=true` to select saved bookmarks. Trip list and detail records expose `bookmarked` and default it to `false` for older trips. Set it with `PATCH /api/trips/{id}/bookmark` and `{"bookmarked":true}` or `{"bookmarked":false}`. This is shared state in the local MongoDB database.

After a class edit, completed trip totals remain visible with a staleness flag. `POST /api/trips/{id}/recalculate` is an explicit single-trip operation. It uses the latest vehicle class and archived pricing stays available for audit. A failed recalculation leaves the saved totals available. Example successful response

```json
{"trip_id":"example_trip","status":"completed","cached":false,"toll_count":1,"api_calls":1}
```

**Processing status.** `GET /api/processing/status` counts currently canonical persisted trips. `vehicles_processed` counts distinct vehicles with at least one such trip. The timestamp describes the last saved trip change.

```json
{"vehicles_processed":1,"trips_detected":2,"completed_trips":1,"pending_trips":1,"failed_trips":0,
 "last_processed_at":"2026-12-02T11:10:00.000Z"}
```

**Live toll jobs.** `GET /api/processing/jobs` returns the latest 30 job records. The standalone API also serves `GET /api/processing/jobs/events` as `text/event-stream`. It sends a named `jobs` event on connection and after persisted job changes. Each event contains the same JSON array as the history endpoint. Keep-alive comments maintain the connection between updates. After reconnecting, use the first event as the current snapshot. The local Lambda adapter continues to serve job history and finished reports.

**CSV downloads.** The three export routes return `text/csv` with attachment filenames `trips.csv`, `tolls.csv`, and `daily_summary.csv`. Their header and column order match the assignment. A daily row is grouped by vehicle, trip start day and currency. A multi-currency trip is represented once per currency in those rows. Trips with mixed currencies have blank scalar cost and currency in `trips.csv`.

Set `NEXT_PUBLIC_DATA_SOURCE=http` and `NEXT_PUBLIC_API_BASE_URL=http://localhost:8080/api` to use the live frontend features. Use the configured port when Compose maps a different host port.

Import the [Postman collection](tolltally.postman_collection.json) for runnable requests or use the [OpenAPI document](openapi.yaml) to generate a client. The collection's paid routes require setting `allowPaidCalls` to `true`.
