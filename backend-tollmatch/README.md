# TollMatch processing backend

Standalone processing pipeline for comparing agency invoices with GPS-derived toll passages. It saves results in MongoDB for the TollTally API and portal to read.

See the [data-flow diagram](../docs/architecture/tollmatch-architecture.md), [codebase guide](../docs/tollmatch-codebase-guide.md), and [runbook](../docs/tollmatch-runbook.md).

## Existing logic reuse

`trip_processing.trip_adapter` reuses the existing TollTally cleaner and trip splitter. It uses each unit's usable vehicle configuration and defaults to `5AxlesTruck` when the class is missing or unrecognized. The same type drives the trip engine's thresholds and is sent to TollGuru. The engine retains its 1 km minimum. The workbook's Trips sheet shows the pricing type, configuration source, and pricing status.

To price saved trips and compare them with invoices, run `python main.py --price-existing-trips`. This selects the newest run with saved trips from `--trips-db`, which defaults to `--source-db`. Pass `--run-id <run_id>` to select a specific run. The command loads GPS once per vehicle, prices trips in parallel, and saves each pricing result as its request completes. `--gps-workers` and `--pricing-workers` control the two worker pools. It then streams invoices, saves reconciliation results in MongoDB, and writes CSV and Excel reports. The referenced GPS source and TollGuru credentials are required for pricing.

Use `python main.py --compare-only --preview --run-id <run_id>` to inspect classifications from saved trips, toll events, GPS, and cached rates. Omit `--preview` to refresh MongoDB and write CSV, Excel, and an audit JSON under `results`. Use `--expected-invoices` to validate the source count before matching. The reviewed October feed and its normalized snapshot use the local-time correction profile automatically. Use `--invoice <path.csv>` or `--invoice-db` and `--invoice-collection` for a different source. For local timestamps, pass the feed's verified `--invoice-timezone-map`.

Add `--changes-csv <path>` to compare the new statuses with the run's saved statuses. With `--preview` this writes only the diff file. Invoice batches are loaded before assignment so the best one-to-one linkage can span batch boundaries. The comparison can also consult nearby raw GPS when the saved trip or toll event does not account for an invoice.

The matcher proposes agency and plaza-pair mappings from unique same-unit passages within 120 seconds. Three or more supporting rows and 90% agreement are required. Directional codes also need corroborating GPS headings or a reviewed crosswalk. Comparison saves the proposals and their evidence in `toll_plaza_map`. It assigns verified passages one-to-one by UTC time difference and compares the assigned passage's tag and plate rates. An unresolved passage with nearby GPS is **Unmatched** with subtype **unverified** and is ineligible for dispute.

Use `--reprice-classes` with `--compare-only` to send saved GPS traces to the configured TollGuru endpoint for missing 2-, 3-, and 5-axle quotes. A completed original quote for the same class is reused. Alternate responses are cached by run, trip, and axle class. The classifier uses exact fleet axle counts first, then trip-level or unit-level voting, and finally the default five-axle quote. Each invoice is excluded from its own vote. The audit lists class sources, classification reasons, sample rows, and unbilled passage counts.

`--evidence <path.json>` accepts reviewed plaza evidence in a `plazas` array with `agency`, `invoice_plaza_code`, `direction`, `provider_toll_id`, `verified`, and `source`. Include `latitude` and `longitude` to support misread checks. Set `verified: false` for unresolved directional codes.

The `billing` array can supply a verified finding for a linked transaction using `agency`, `transaction_id`, `verified: true`, `source`, and `finding`. Add `expected_rate` when the source establishes the correct charge. An amount equal to the higher plate rate is classified as **Plate overcharge**. When the billing method is missing, the result records the assumption and remains ineligible for dispute.

The shared splitter uses a 250 m stay radius and a 15-minute dwell minimum before classifying a stay. Known depots end a trip after 30 minutes. Customer, port, and intermodal facilities end a trip after 45 minutes. Truck stops, rest areas, and unlabelled stays generally require eight hours. Brief movement between stays is merged only when the pings stay inside the same supplied facility polygon, the transfer lasts no more than five minutes, and its path is no longer than 500 m. The engine uses available speed and ignition observations, checks directional movement through yards and queues, and keeps the distance floor at **1 km**, including terminal fragments. It records origin/destination stay IDs when available, estimates driving and idle time, and tracks unread GPS time separately.

Pass `--trip-geofences facilities.geojson` to snap stays to known facilities. Supply a GeoJSON FeatureCollection of Polygon or MultiPolygon features with `properties.id` and `properties.kind`. Supported kinds are `depot`, `customer`, `port`, `intermodal`, `truck_stop`, and `rest_area`. Alternatively, use the `trip_geofences` field in a vehicle configuration. Without facility geometry the splitter uses its general stay and gap rules and cannot safely join stays based on facility identity.

GPS timestamps with an explicit UTC offset are converted directly to UTC. For naive local timestamps, provide `--gps-timezone America/Chicago` for a single-zone source or include a per-record `time_zone`, `timezone`, or `tz` IANA field for multi-zone sources. Per-record zones take precedence. Naive timestamps without a known zone, and local times ambiguous or nonexistent at a daylight-saving transition, are excluded and recorded as invalid instead of being guessed as UTC. Supply an explicit offset for ambiguous local times.

GPS intervals of 15 minutes or longer are flagged. Plausible shorter dropouts can remain inside one trip, while impossible jumps and extended unknown routes create coverage boundaries. The 24-hour target uses trip-ending stays where possible and records a warning when no safe cut exists. During a full TollMatch run with provider credentials, the ticket check can join two segments up to 24 hours apart when GPS resumes within 2 km, or across a gap up to 30 minutes. The full joined trace must confirm the ticket entry before the split and the exit after it. The check uses the ordered plaza IDs when the ticket ID is absent. An impossible GPS jump remains a boundary.

## Setup and run

From this directory, run against uploaded MongoDB inputs. The source database defaults to `tollmatch` and the GPS collection to `tollmatch_gps_raw`. The invoice collection is detected from its fields.

```powershell
python -m pip install -r requirements.txt
$env:MONGO_URI = 'mongodb://localhost:27017'
$env:MONGO_DB = 'tollmatch'
python main.py
```

Invoice collection discovery checks all accessible MongoDB databases for invoice-shaped records, including the existing collection name `tollmatch_ivoices_raw`. If detection is ambiguous, specify `--invoice-db name --invoice-collection name`. Set `MONGO_SOURCE_DB` or pass `--source-db name` for a different GPS source database. For local files, pass both `--gps path.parquet --invoice path.csv` instead.

Set `TOLLGURU_API_URL` and `TOLLGURU_API_KEY` to enable pricing. Without them, trip reconstruction and persistence run, with pricing recorded unavailable. Optional `--from` and `--to` are UTC inclusive/exclusive date bounds (`YYYY-MM-DD`). `TOLLMATCH_GAP_FLAG_MINUTES` defaults to 15 minutes; this is a data quality threshold, not a trip boundary. `TOLLMATCH_MATCH_WINDOW_MINUTES` defaults to 30 minutes, a conservative initial matching window pending observation of invoice timestamps against provider events; adjust to the agency feed's precision.

Trip reconstruction displays a live progress bar with units completed/remaining, the current unit, and an ETA. Independent per-trip TollGuru requests then run concurrently using `TOLLMATCH_WORKERS` (default `5`), with a second progress bar for pricing. Reconciliation runs after pricing finishes.

When reading from MongoDB, the pipeline discovers the unit field and groups GPS records by it. Invoice normalization recognizes common header variants, including FleetS CSV headers, and preserves every parsed row. Supply documented toll-zone geometry with `--toll-zones` to flag GPS gaps near known plazas. TollGuru is the active pricing source. Ticketed events can use the nested exit timestamp, with entry time available as a fallback.

For the October MongoDB feed, a compare-only rerun uses the existing trip boundaries and prices, applies the reviewed invoice timezone profile automatically, and does not call TollGuru:

```powershell
python main.py --compare-only --run-id tm_208a9d833c04d2f16aafba6a
```

That profile is for the reviewed October feed, whose local invoice times carried UTC labels. It uses IANA timezones and has plaza overrides where an agency crosses timezone boundaries. The full command automatically applies it when it detects `tollmatch.tollmatch_ivoices_raw`. Supply a profile appropriate to the source when processing another local-time feed. A profile can define `default`, `agencies`, and per-agency `plazas`. Set `reinterpret_utc` only when the feed stores local clocks with a UTC label. If a local invoice's timezone cannot be resolved, its time remains unavailable and Data Quality records the reason. Posting dates and GPS timestamps retain their existing handling.

Use the full command to split trips again and send fresh pricing requests using the new vehicle configuration. `--price-existing-trips` uses the type already stored with each trip, so an older 3-axle run still prices those trips as 3-axle.

Open `/tollmatch` in the frontend to browse runs, invoice details, units, trip maps, and data quality. The backend reads the `tollmatch` MongoDB database by default. Set `TOLLMATCH_DB` in the backend environment when the pipeline writes to a different database. See the [pipeline audit and endpoint reference](../docs/tollmatch-audit.md).

## Collections

See the [MongoDB collection and join-key guide](../docs/tollmatch-codebase-guide.md#mongodb-records-and-join-keys) for the saved inputs, trips, passages, reconciliation results, plaza proposals, and class pricing cache.
