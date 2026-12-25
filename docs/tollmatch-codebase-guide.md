# TollMatch codebase guide

Start with the [architecture diagram](architecture/tollmatch-architecture.md) for the system boundaries. Use this guide to trace a result from the invoice source through Python, MongoDB, the API, and the portal.

## Where to look

| If you need to change | Start here |
| --- | --- |
| CLI options, stage order, or how a saved run is replayed | [`backend-tollmatch/main.py`](../backend-tollmatch/main.py). Start with `main()`, `compare_saved_tolls()`, and `reconcile_with_gps()`. Defaults are in [`config.py`](../backend-tollmatch/config.py). |
| Invoice columns, text IDs, local clocks, or entry and exit fields | [`invoice_ingestion.py`](../backend-tollmatch/ingestion/invoice_ingestion.py) and [`identifiers.py`](../backend-tollmatch/ingestion/identifiers.py). The reviewed feed uses [`october_invoice_timezones.json`](../backend-tollmatch/ingestion/october_invoice_timezones.json). The same ID helper is used in [GPS ingestion](../backend-tollmatch/ingestion/gps_ingestion.py). |
| Trip splitting, GPS cleaning, or ticket-road bridges | [`backend/processors/trip_engine.py`](../backend/processors/trip_engine.py) holds the shared engine. [`trip_adapter.py`](../backend-tollmatch/trip_processing/trip_adapter.py) calls it and [`trip_processor.py`](../backend-tollmatch/trip_processing/trip_processor.py) groups the work by unit and records GPS gaps. |
| Original event prices or raw TollGuru fields | [`toll_calculator.py`](../backend-tollmatch/toll_processing/toll_calculator.py) converts a provider result into passage records. The shared engine sends the GPS request. |
| GPS evidence, plaza codes, or directional conflicts | [`saved_gps.py`](../backend-tollmatch/reconciliation/saved_gps.py) retrieves nearby pings. [`plaza_mapping.py`](../backend-tollmatch/reconciliation/plaza_mapping.py) proposes plaza pairs and checks headings. [`verification.py`](../backend-tollmatch/ingestion/verification.py) loads the reviewed crosswalk and optional evidence. |
| One-to-one assignment, duplicates, final statuses, or unbilled tolls | [`status_classifier.py`](../backend-tollmatch/reconciliation/status_classifier.py) builds candidates and classifies rows. [`assignment.py`](../backend-tollmatch/reconciliation/assignment.py) resolves competing invoice–passage pairs. |
| Class repricing or axle inference | [`repricing.py`](../backend-tollmatch/reconciliation/repricing.py) loads saved GPS traces, caches quotes, and aligns new prices to original events. [`vehicle_rates.py`](../backend-tollmatch/reconciliation/vehicle_rates.py) selects the comparison class. |
| MongoDB writes, workbook sheets, or CSV columns | [`database/mongodb.py`](../backend-tollmatch/database/mongodb.py) handles persistence. [`excel_report.py`](../backend-tollmatch/reporting/excel_report.py) defines the CSV and Excel columns. `classification_audit()` in [`main.py`](../backend-tollmatch/main.py) builds the JSON audit. |
| Dashboard counts, filters, downloads, or trip evidence | Rust routes in [`backend/src/tollmatch.rs`](../backend/src/tollmatch.rs) and aggregation in [`tollmatch_insights.rs`](../backend/src/tollmatch_insights.rs). The frontend starts at [`frontend/app/tollmatch`](../frontend/app/tollmatch) and uses [`tollmatch-api.ts`](../frontend/services/tollmatch-api.ts) for request paths and labels. |

## How a row gets its classification

1. `load_invoice_records()` preserves the source identifiers and resolves the toll timestamp to UTC. Posting time stays separate. A missing or unresolved transaction time is recorded as a quality issue.
2. `learn_plaza_pairs()` groups observations by agency, entry code, and exit code. It proposes a mapping using unique same-unit passages within 120 seconds, at least three supporting observations, and at least 90% agreement. Directional codes need a compatible GPS heading or reviewed direction evidence. Rates play no part in establishing a plaza mapping.
3. `gather_candidates()` checks unit, plaza identity, and time using a default 30-minute window. Ticket roads require both endpoints, and the entry clock is checked when supplied. The assignment maximizes one-to-one coverage, then minimizes total time difference. Ties without a unique assignment remain unlinked. A second charge can be a duplicate when it shares a confirmed passage, tag, and amount within 60 seconds of the primary charge.
4. `class_decisions()` uses an explicit fleet axle count when available. Otherwise, a linked charge contributes a vote when exactly one of the 2-, 3-, and 5-axle classes has a tag or plate rate within one cent. The row under evaluation is excluded from its own vote. Trip consensus needs at least two votes with 80% agreement. Unit consensus needs at least five votes with 80% agreement. The fallback is the five-axle quote. `tollguru_type` records the original pricing input and `truck3plus` is a trip-engine grouping.
5. `reconcile()` writes one final outcome per invoice. A linked invoice with the matching tag rate and GPS support within five minutes and 300 m can be `gps-rate`. Amount equality without that GPS support can be `rate`. An unlinked row without GPS within 15 minutes is `no-gps`. A verified plaza can support `misread` when every available ping within 15 minutes is more than 2 km away. Missing passage evidence or an amount difference against a default or unavailable reference rate can produce `unmatched` with subtype `unverified`. Specific billing or policy findings require supporting evidence.

For a concrete example, transaction `240263563640555` for unit `8425` in the validated October run linked to Shady Grove Road. Its saved rate was $2.28, and a GPS observation was about 53 m from the plaza, so its match type was `gps-rate`. The audit records that the pricing class was a default.

## MongoDB records and join keys

The default database is `tollmatch`. Start every run-level lookup with `run_id`. A trip references its original GPS via `gps_points_ref`, which can include source database, collection, unit, and time bounds.

| Collection | What to look for |
| --- | --- |
| `tollmatch_pipeline_runs` | Run state, recorded input locations, and summary counts. |
| `tollmatch_gps_raw`, `tollmatch_invoices_raw`, `tollmatch_units` | Normalized inputs and unit summaries. Imported source data can be shared or live in a separate database. Check the run's `inputs` field before querying a source collection. |
| `tollmatch_trips`, `tollmatch_gps_gaps` | Trip boundaries, GPS references, and coverage gaps. Follow `trip_id` from a calculated event. |
| `tollmatch_toll_events`, `tollmatch_tollguru_responses` | Original calculated passages and provider responses. Follow `matched_toll_event_id` from an invoice to `event_id`. Reconciled rate and class fields can be attached to the original event. |
| `toll_plaza_map`, `tollmatch_class_pricing_cache` | Saved compare-only plaza proposals and their verification flags. The class cache holds quotes keyed by `run_id`, `trip_id`, and `axle_class`. |
| `tollmatch_reconciliation`, `tollmatch_unbilled_tolls`, `tollmatch_quality_logs` | Final invoice rows, unused unique passages, and quality issues. A duplicate points to the primary transaction and candidate event without taking another passage assignment. |

Read `match_type` for the detailed dashboard label and `status` for the broader grouping. For example, both `gps-rate` and `rate` have the status `Matched`. Read `reason_code`, `subtype`, `class_source`, and `billing_method_assumed` before interpreting `expected_rate` and `delta`. The `disputable` field identifies whether a finding has enough evidence to be treated as disputable. Monetary fields use MongoDB Decimal128.

## API and tests

The portal lives at `/tollmatch`. The browser gets selectable runs from `GET /api/tollmatch/fleets` and reads run data under `GET /api/fleet/{id}/...`. Here, `id` is the pipeline `run_id`. The `insights` route serves category counts. The `reconciliation` and `reconciliation.csv` routes serve invoice details and exports. The `trips/{trip}` route serves trip and GPS evidence.

Start regression work in [`test_final_classification.py`](../backend-tollmatch/tests/test_final_classification.py) for mapping, class votes, statuses, and passage accounting. [`test_pipeline.py`](../backend-tollmatch/tests/test_pipeline.py) covers stage integration and specific invoice examples. [`test_trip_engine.py`](../backend/tests/test_trip_engine.py) covers shared trip reconstruction. [`backend/tests/tollmatch.rs`](../backend/tests/tollmatch.rs) checks the API against a populated MongoDB run.
