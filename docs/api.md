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
| `POST /api/tolls/process` | JSON `vehicles`, optional `date`, `max_calls` | `trips`, `vehicles`, `api_responses`, `tolls` | Smoke passed · upstream failures, retries, caching, and write recovery |
| `POST /api/tollguru/calculate` | Legacy vehicle-day JSON `vehicles`, optional `date`, `max_calls` | `vehicles`, `gps_points`, `api_responses` | Smoke passed · legacy request and cache |
| `GET /api/day3/analyze` | `vehicle`, optional `date`, `retry=true` | `vehicles`, `gps_points`, `trips`, `day3_analyses`, optional `tolltally_baselines` | Smoke passed · all strategies, fallback date and incomplete results |
| `GET /summary` | `vehicle`, `from`, `to` | `trips`, `vehicles`, `tolls` | Smoke passed · date filters and currency totals |
| `GET /vehicles` | `vehicle`, `from`, `to` | `vehicles`, `gps_points`, `trips` | Smoke passed · configured vehicles |
| `GET /vehicles/{id}` | `from`, `to` | `vehicles`, `gps_points`, `trips` | Smoke passed · GPS and cost statistics |
| `GET /vehicles/{id}/trips` | `from`, `to`, `status`, `page`, `limit`, `sort` | `trips` | Smoke passed · vehicle filter and pagination |
| `GET /trips` | `vehicle`, `from`, `to`, `status`, `page`, `limit`, `sort` | `trips` | Smoke passed · UTC date and status filters |
| `GET /trips/{id}` | Trip ID in path | `trips`, `tolls` | Smoke passed · geometry, tolls and missing resource |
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

## Imports and reports

Example server-side request body `{"file_path":"../data/vehicles.csv","batch_size":500}`. Paths must resolve inside `IMPORT_DIR`. Optional `vehicle_id` imports a single vehicle. Multipart uploads accept one CSV or Parquet file up to 64 MiB and return the same report schema. The server validates the extension and identifies the format before passing the file to the processor. An import can partially persist a batch before a later processing or database failure. Use the import ID to check its stored report.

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

Supply 1–50 vehicle IDs. Omit `date` for a full vehicle history scan, including midnight crossings. An optional protected interval is an object with `vehicle_id`, RFC 3339 `start`, and RFC 3339 `end`. Use reliable ticket entry and exit evidence. A date-scoped run replaces canonical trips overlapping that UTC day. Run the same scope again after changing GPS or vehicle configuration.

```json
{
  "total_trips_detected":1,"total_trips_saved":1,"total_inserted":1,
  "total_updated":0,"total_skipped":0,"total_superseded":0,
  "vehicles":[{"vehicle_id":"921744111967402","status":"completed","trips_detected":1,"trips_saved":1,
    "inserted":1,"updated":0,"skipped":0,"superseded":0,"threshold_minutes":60,
    "trip_ids":["example_trip"],"details":"14 raw GPS points, 1 valid trips, 0 skipped segments"}]
}
```

Toll processing request example `{"vehicles":"921744111967402","date":"2026-12-02","max_calls":10}`. This route also accepts `"vehicles":"all"`. The budget applies to upstream attempts including retries, defaults to 10 and is capped at 100. Cached responses consume zero calls. Rows with an exhausted budget are `deferred`.

```json
{"api_calls":1,"results":[{"trip_id":"example_trip","status":"completed","cached":false,"toll_count":3}]}
```

A failed result has `status: "failed"`, `error: {code, message}`, and `failure_persisted`. Use `GET /trips/{id}` for the committed toll cost and route.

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

**Trips and tolls.** Trips, tolls and reports use 1-based `page` (default 1) and `limit` (default 50, maximum 200). The timestamp sort defaults to descending, with a stable identifier tie-break. Pass `sort=asc` for earliest first. `vehicleId` and `pageSize` are accepted as aliases. Trip filters accept `status=detected|completed|failed`. Trip date filters use start date. Toll date filters use event date with trip date as a fallback.

```json
{"items":[{"trip_id":"example_trip","vehicle_id":"921744111967402","status":"completed",
  "start_time":"2026-12-02T10:00:00.000Z","end_time":"2026-12-02T10:13:00.000Z",
  "duration_seconds":780,"distance_km":2.17,"toll_count":3,"toll_cost":8.25,"currency":"USD"}],
 "page":1,"limit":50,"total":1}
```

`GET /trips/{id}` returns the trip object with `route_geometry` as a GeoJSON LineString, `route.polyline` when the provider supplies one, `start_coordinates`, `end_coordinates`, `gps_quality`, `cost_by_currency`, and `tolls`. The LineString uses the stored GPS trace. A toll detail, trip toll entry, or item from `GET /tolls` has this shape:

```json
{"toll_id":"example_toll","trip_id":"example_trip","vehicle_id":"921744111967402","toll_name":"Exit",
 "road":"Turnpike","toll_type":"ticket","timestamp":"2026-12-02T10:13:00.000Z","charge":3.0,
 "charge_basis":"cashCost","currency":"USD","coordinates":[-87.75,41.67],"entry_name":"Entry",
 "exit_name":"Exit","entry_time":"2026-12-02T10:00:00.000Z","exit_time":"2026-12-02T10:13:00.000Z",
 "entry_coordinates":null,"exit_coordinates":[-87.75,41.67]}
```

Unaffiliated payment options are not added together. A completed mixed-currency trip or aggregate has null scalar cost and currency. Read the currency breakdown. A failed or detected trip has null toll count and cost, while a completed toll-free trip has numeric zeros.

**Processing status.** `GET /api/processing/status` counts currently canonical persisted trips. `vehicles_processed` counts distinct vehicles with at least one such trip. The timestamp describes the last saved trip change.

```json
{"vehicles_processed":1,"trips_detected":2,"completed_trips":1,"pending_trips":1,"failed_trips":0,
 "last_processed_at":"2026-12-02T11:10:00.000Z"}
```

**CSV downloads.** The three export routes return `text/csv` with attachment filenames `trips.csv`, `tolls.csv`, and `daily_summary.csv`. Their header and column order match the assignment. A daily row is grouped by vehicle, trip start day and currency. A multi-currency trip is represented once per currency in those rows. Trips with mixed currencies have blank scalar cost and currency in `trips.csv`.

For the existing mock frontend, map its camelCase view models to the fields above. For example, calculate `pageCount` from `Math.ceil(total / limit)`, map `trip_id` to `id`, and convert `duration_seconds` to minutes. After mapping the views you want to connect, set `NEXT_PUBLIC_DATA_SOURCE=http` and `NEXT_PUBLIC_API_BASE_URL=http://localhost:8080/api` for the HTTP client. Use the configured port when Compose maps a different host port. Additional mock analytics and vehicle mutation routes are outside this API inventory.

Import the [Postman collection](tolltally.postman_collection.json) for runnable requests or use the [OpenAPI document](openapi.yaml) to generate a client. The collection's paid routes require setting `allowPaidCalls` to `true`.
