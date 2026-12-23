# TollMatch processing backend

Standalone file-processing pipeline. It writes only to `tollmatch_*` collections and does not start the TollTally application.

## Existing logic reuse

`trip_processing.trip_adapter` reuses the existing TollTally cleaner and trip splitter. It uses each unit's usable vehicle configuration and defaults to `5AxlesTruck` when the class is missing or unrecognized. The same type drives the trip engine's thresholds and is sent to TollGuru. The engine retains its 1 km minimum. The workbook's Trips sheet shows the pricing type, configuration source, and pricing status.

To price saved trips and compare them with invoices, run `python main.py --price-existing-trips`. This selects the newest run with saved trips from `--trips-db`, which defaults to `--source-db`. Pass `--run-id <run_id>` to select a specific run. The command loads GPS once per vehicle, prices trips in parallel, and saves each pricing result as its request completes. `--gps-workers` and `--pricing-workers` control the two worker pools. It then streams invoices, saves reconciliation results in MongoDB, and writes CSV and Excel reports. The referenced GPS source and TollGuru credentials are required for pricing.

To run only invoice comparison, use `python main.py --compare-only --run-id <run_id>`. It uses saved trips and toll events, refreshes that run's `tollmatch_reconciliation` rows and dashboard totals, and writes `tollmatch_comparison_*` CSV and Excel files under `results`. The known `tollmatch.tollmatch_ivoices_raw` October feed automatically uses the reviewed local-time correction profile. Use `--invoice <path.csv>` or `--invoice-db` and `--invoice-collection` to compare a different invoice source. The command makes no TollGuru requests.

The existing engine splits on stops and discontinuities and uses fragment recovery and a 24-hour safe-stop rule. Supplemental gap detection uses its own configurable threshold, with a 15-minute default.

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

Collections are `tollmatch_pipeline_runs`, `tollmatch_gps_raw`, `tollmatch_gps_gaps`, `tollmatch_invoices_raw`, `tollmatch_trips`, `tollmatch_toll_events`, `tollmatch_tollguru_responses`, `tollmatch_reconciliation`, `tollmatch_unbilled_tolls`, and `tollmatch_quality_logs`. Every record is scoped by `run_id`. Pipeline run documents contain summary metadata only; detailed GPS, gaps, quality issues, toll events, and raw provider responses live in separate collections to stay within MongoDB's document size limit. Trip documents reference GPS records instead of embedding the full point list. Compound unique indexes make per-run replacement idempotent while preserving historical runs. Financial amounts are BSON Decimal128.
