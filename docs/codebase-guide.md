# TollTally codebase guide

TollTally turns vehicle records and GPS positions into trips, calculates tolls for those trips, and displays the results in a dashboard. Use this guide to find the file responsible for a feature. The file links open the source code.

## How the pieces fit together

| Part | Responsibility |
| --- | --- |
| Next.js frontend | Displays pages, sends requests to the Rust API and shows progress and results. |
| Rust backend | Handles requests, runs Python processors, coordinates background jobs and reads and writes MongoDB. |
| Python processors | Validate files, clean GPS points, find trip boundaries and compare toll calculation methods. |
| MongoDB | Stores vehicles, GPS points, trips, tolls, reports and job progress. |
| TollGuru | External service that calculates tolls from a GPS track and vehicle configuration. |

### Follow one GPS upload

1. **Upload.** The GPS form sends a Parquet file to Rust. Rust starts `gps_processor.py`, which reads the file in batches and checks each record.
2. **Save GPS points.** Rust saves valid records in MongoDB and records rejected rows in the import report.
3. **Detect trips.** Rust loads stored GPS points for the affected vehicles. `trip_bridge.py` passes them to `trip_engine.py`, which cleans the points and decides where trips start and end.
4. **Save trips.** Rust saves the detected trips and sends live counts to the Imports page. A detected trip may already exist, so the inserted count can be lower than the detected count.
5. **Calculate tolls.** When the user starts a toll job, the background worker processes stored trips, reuses matching results when possible and requests new calculations from TollGuru when needed.
6. **View results.** The dashboard, trip details, Toll Explorer and CSV exports read the saved results through the API.

## Where are the routes?

| What you are looking for | Where to start |
| --- | --- |
| Backend URL and handler | [backend/src/lib.rs](../backend/src/lib.rs) · `app()` maps HTTP methods and paths to Rust functions. For example, `POST /api/trips/detect` calls `day2_routes::detect_trips()`. |
| API calls made by the browser | [frontend/services/http-api.ts](../frontend/services/http-api.ts) · Look for the endpoint or a method such as `detectTrips()` or `openImportEvents()`. |
| Browser page URL | [frontend/app/](../frontend/app/) · The folder determines the URL. For example, [imports/page.tsx](../frontend/app/imports/page.tsx) opens at `/imports`. |
| Sidebar links and labels | [frontend/lib/navigation.ts](../frontend/lib/navigation.ts) · `NAV_ITEMS` lists the menu entries. |

## Rust backend

### Startup and database

| File | What it does |
| --- | --- |
| [main.rs](../backend/src/main.rs) | Starts the local API server, initializes MongoDB, handles interrupted imports and starts the toll worker. |
| [db_init.rs](../backend/src/db_init.rs) | `connect_db()` opens MongoDB. `init_db()` creates missing collections and indexes, including duplicate protection. `backfill_gps_dates()` fills missing dates on older GPS records. |
| [bin/init_db.rs](../backend/src/bin/init_db.rs) | Runs database setup separately. The optional `--backfill-gps` flag runs the GPS date migration. |
| [bin/lambda.rs](../backend/src/bin/lambda.rs) | Starts the same API router in AWS Lambda. |
| [api.rs](../backend/src/api.rs) | Provides shared helpers for dates, GPS points, logging, errors and fingerprints used to compare inputs. |

### Imports, trips and tolls

| File | What it does |
| --- | --- |
| [import_routes.rs](../backend/src/import_routes.rs) | Handles uploads and files already on the server. `run_import()` coordinates the import, `process_file()` reads Python output and `save_batch()` writes records. `events()` streams progress and `download_report()` returns the result file. |
| [day2_routes.rs](../backend/src/day2_routes.rs) | Handles trip detection. Both manual recalculation and GPS imports use `detect()`. It loads GPS and vehicle settings, calls the Python bridge and saves each trip with `save_trip()`. `reconcile_scope()` handles older trips replaced by a new detection run. |
| [processing_jobs.rs](../backend/src/processing_jobs.rs) | Manages background toll jobs. `create()` queues work, `run_batch()` processes a group of trips, `events()` streams job updates and `download()` returns the report. |
| [trip_tolls.rs](../backend/src/trip_tolls.rs) | Calculates tolls for stored trips. `process_trip()` handles an individual trip, `normalize()` converts the service response into toll records and `recalculate()` handles a single-trip recalculation request. |
| [toll_routes.rs](../backend/src/toll_routes.rs) | Provides the vehicle-and-date calculation path. `calculate_tolls()` groups GPS data and `calculate_group()` handles a group’s TollGuru response. |
| [ticket_splitting.rs](../backend/src/ticket_splitting.rs) | Handles ticket roads, where the charge depends on both entry and exit. `locate()` matches toll events to GPS points. `continuation()` checks whether the next GPS segment connects. An unfinished crossing can stay pending until the exit is available. |
| [day3_routes.rs](../backend/src/day3_routes.rs) | Handles `GET /api/day3/analyze`. `analyze_vehicle()` selects vehicle data and `analyze_day()` runs the Python comparison for a day. |

### Dashboard and vehicle data

| File | What it does |
| --- | --- |
| [dashboard.rs](../backend/src/dashboard.rs) | Supplies dashboard totals, vehicles, trips, tolls and import history. Start with `summary()` for totals, `trip()` for trip details and `export_daily()` for daily CSV output. |
| [explorer.rs](../backend/src/explorer.rs) | Groups toll data for Toll Explorer. `by_date()` and `by_vehicle()` provide the two main views. `overview()` supplies the vehicle profile. |
| [vehicle_settings.rs](../backend/src/vehicle_settings.rs) | `patch_vehicle()` saves vehicle edits. `toll_staleness()` checks whether existing toll calculations may be outdated after a configuration change. |

## Python processors

The project uses **Day 2** for trip detection and **Day 3** for comparing calculation methods. These names describe processing stages.

| File | What it does |
| --- | --- |
| [vehicles_processor.py](../backend/processors/vehicles_processor.py) | Reads the vehicle CSV. `normalize_vehicle()` puts fields into a consistent format and `validate_vehicle()` checks the configuration. |
| [gps_processor.py](../backend/processors/gps_processor.py) | Reads uploaded Parquet files in batches. `process_gps()` runs the import checks. `normalize_gps()` and `validate_gps()` handle vehicle IDs, timestamps and coordinates. |
| [stream_parquet.py](../backend/processors/stream_parquet.py) | Standalone utility that prints one JSON record per line, optionally for one vehicle. `as_utc()` converts timestamps to UTC. The upload flow reads Parquet directly in `gps_processor.py`. |
| [trip_bridge.py](../backend/processors/trip_bridge.py) | Connects Rust to the Python trip engine. `main()` reads the request, calls the engine and returns trip data and GPS quality information as JSON. |
| [trip_engine.py](../backend/processors/trip_engine.py) | Contains the trip detection rules. `clean_points()` prepares GPS data, `detect_stops()` finds stops and `split_vehicle()` uses stops and protected time intervals to decide trip boundaries. |
| [day3_engine.py](../backend/processors/day3_engine.py) | `analyze()` compares tolls calculated from a whole day, detected trips and 30-minute segments. `compare()` highlights differences. The engine also checks how splitting a ticket-road crossing affects results. |

## Frontend

| File or folder | What it does |
| --- | --- |
| [app/layout.tsx](../frontend/app/layout.tsx) and [components/](../frontend/components/) | The layout wraps the pages. Feature folders such as `trips`, `vehicles`, `explorer`, `transactions` and `reports` contain the screens and controls. |
| [imports-view.tsx](../frontend/components/imports/imports-view.tsx) | Opens the live import event stream and passes updates to the upload cards and processing panel. |
| [import-upload-card.tsx](../frontend/components/imports/import-upload-card.tsx) | Handles file selection, upload progress, GPS row counts and automatic trip detection after upload. |
| [live-processing-pipeline.tsx](../frontend/components/imports/live-processing-pipeline.tsx) and [trip-progress.tsx](../frontend/components/imports/trip-progress.tsx) | The panel starts manual trip detection and toll jobs. Both trip detection flows use the same progress display. |
| [services/api.ts](../frontend/services/api.ts) and [contract.ts](../frontend/services/contract.ts) | Select the live API or [mock data](../frontend/services/mock-api.ts) and define the operations available to the UI. |
| [http-models.ts](../frontend/services/http-models.ts), [explorer-models.ts](../frontend/services/explorer-models.ts) and [types/index.ts](../frontend/types/index.ts) | Describe API responses and the data structures used by the screens. |
| [hooks/use-tolltally.ts](../frontend/hooks/use-tolltally.ts) | Loads and refreshes data for the screens. Examples include `useTrips()`, `useVehicles()` and `refreshAllData()`. |

## Where to make a change

| Task | Start here |
| --- | --- |
| Change which GPS records are accepted | `gps_processor.py` → `validate_gps()` |
| Change when a stop creates a new trip | `trip_engine.py` → `detect_stops()` and `split_vehicle()` |
| Trace the **Recalculate all trips** button | `live-processing-pipeline.tsx` → `http-api.ts` → `day2_routes.rs` → `trip_bridge.py` |
| Trace **Recalculate Tolls** on one trip | [trip-detail-view.tsx](../frontend/components/trips/trip-detail-view.tsx) → `http-api.ts` → `trip_tolls.rs` |
| Change the live trip counters | `day2_routes.rs` counts results → `import_routes.rs` publishes them → `trip-progress.tsx` displays them |
| Check a ticket crossing split between GPS segments | `ticket_splitting.rs` and [its integration tests](../backend/tests/ticket_splitting.rs) |

For more detail, see the [API guide](api.md), [database guide](database.md) and [processing pipeline](pipeline.md). The [processor tests](../backend/tests/test_processors.py) and [API smoke tests](../backend/tests/smoke.py) show example inputs and expected results. [export_results.py](../backend/export_results.py) downloads trip, toll and daily summary CSVs from a running backend.
