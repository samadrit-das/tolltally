# Backend handoff

The backend contracts are ready for local Next.js integration. The API uses the existing Day 2 trip engine. The current frontend runs in mock mode and needs the view-model mapping documented in the [API contract](api.md).

## Pipeline evidence

| Stage | Verification |
| --- | --- |
| Vehicle CSV → Python → MongoDB | The fixture covered a leading-zero ID, an invalid row, exact duplicates, and conflicting configurations. The repository sample inserted its selected vehicle. |
| GPS Parquet → Python → MongoDB | The fixture covered invalid coordinates and repeated imports. A BSON timestamp and an RFC 3339 timestamp with a non-UTC offset were backfilled, and reimport inserted zero duplicates. The repository sample inserted 17,187 points for the selected vehicle. |
| GPS → Day 2 → trips | Detection produced the expected trip, retained the same ID on replay, updated it after an appended point, and superseded it after its start changed. |
| Trips → mocked TollGuru → MongoDB | An HTTP 500 retried successfully. The normalized tolls included repeated ticket visits, and a repeat calculation reused the full response without a new call. A forced MongoDB write failure recovered using the same cached response. Tests covered HTTP 400, 429 with Retry-After, malformed JSON, separate currencies, zero cost, and removal of obsolete toll records. |
| Day 3 → MongoDB | Tested independently completed strategies, latest usable UTC day selection, cached analysis, and a failed Day 2 segment with an exact failed-CSV export. Canonical trip totals retained their prior values during the comparison. |
| MongoDB → reads and downloads | Tested dashboard rollups, vehicle list and details, trip list and route details, toll list and details, import reports, processing status, CORS, and deterministic canonical CSV downloads. |
| Local Lambda | Sent HTTP API Gateway v2 requests through a local Lambda Runtime API stub and verified JSON success and error responses against MongoDB. |

`cargo check --locked` and `cargo check --locked --all-features` compiled successfully. `cargo test --locked --all-features` passed 3 Rust tests. `python -B -m unittest discover -s tests -p 'test_*.py' -v` passed 4 Python tests. The HTTP smoke test in `backend/tests/smoke.py` passed, including both repository samples and the Lambda adapter. OpenAPI and Postman parsed with 21 primary paths each.

The final image built and started with `docker compose --profile frontend up --build -d --wait` and `TOLLTALLY_API_PORT=8081`. MongoDB and the backend passed their health checks. The backend returned the persisted processing status and a five-axle vehicle record. The optional frontend returned HTTP 200 on port 3000 in mock mode. Port 8080 belonged to an existing local service.

See the [endpoint inventory](api.md#endpoints) for methods, collections and verification status. Examples and error contracts are in the same document.

## Change inventory

| File | Change |
| --- | --- |
| `backend/src/main.rs` | Native server startup and configurable bind address. |
| `backend/src/lib.rs` | Shared Axum router, route aliases, multipart size limit, CORS and JSON error middleware registration. |
| `backend/src/api.rs` | Shared date, coordinate record, fingerprint and error handling routines. |
| `backend/src/db_init.rs` | Collection and index setup, legacy index compatibility and safe GPS timestamp backfill. |
| `backend/src/bin/init_db.rs` | Database initialization and optional backfill command. |
| `backend/src/import_routes.rs` | Controlled path and multipart imports, batched upserts and persistent reports. |
| `backend/processors/vehicles_processor.py` | Vehicle type and axle normalization while keeping string IDs. |
| `backend/processors/trip_bridge.py` | Marshals Day 2 results and sets the specific TollGuru vehicle type. |
| `backend/src/day2_routes.rs` | Ordered GPS retrieval, bridge validation, deterministic trip persistence and reconciliation. |
| `backend/src/trip_tolls.rs` | Canonical per-trip HTTP requests, retries, caching, toll normalization, and publication. Includes Rust tests. |
| `backend/src/toll_routes.rs` | Legacy vehicle-day calculation with mixed timestamp sorting and guarded provider errors. |
| `backend/src/day3_routes.rs` | UTC date selection, analysis caching and persisted comparisons. |
| `backend/processors/day3_engine.py` | Independent comparison strategies, ticket evidence, failures and trace diagnostics. |
| `backend/src/dashboard.rs` | Overview, vehicles, trips, tolls, status and CSV read endpoints. |
| `backend/export_results.py` | Downloads canonical CSV files and preserves the prior experimental summary. |
| `backend/src/bin/lambda.rs` | Optional Lambda HTTP adapter using the shared router. |
| `backend/Cargo.toml`, `backend/Cargo.lock` | Multipart, CORS and optional Lambda dependencies. |
| `backend/tests/test_processors.py` | Processor regression tests. |
| `backend/tests/smoke.py` | MongoDB integration, sample data, mock provider and Lambda runtime verification. |
| `compose.yaml` | MongoDB and backend startup, readiness, host port configuration and optional frontend. |
| `backend/Dockerfile.rust`, `backend/.dockerignore` | Rust build and Python runtime packaging with a restricted Docker build context. |
| `frontend/Dockerfile`, `frontend/.dockerignore` | Container packaging for the existing Next.js application. |
| `backend/.env.example` | Environment variable template. |
| `README.md`, `backend/README.md` | Startup, environment, sample workflow, tests, troubleshooting and local Lambda instructions. |
| `docs/api.md`, `docs/database.md`, `docs/pipeline.md` | API contracts, schema, migration and processing flow. |
| `docs/accuracy.md` | Day 3 behavior, historical results and offline sample diagnostics. |
| `docs/openapi.yaml`, `docs/tolltally.postman_collection.json` | Machine-readable API contract and runnable collection with opt-in paid routes. |
| `AI_NOTES.md` | Persistence decisions and test boundaries. |
| `docs/backend-verification.md` | Implementation and verification report. |
| `results/trips.csv`, `results/tolls.csv`, `results/daily_summary.csv` | Assignment exports from the existing local database. |
| `results/day3_summary.csv` | Preserved historical experimental rows from the prior daily summary. |

## Outstanding validation

The existing MongoDB volume has two detected trips and zero completed canonical calculations. Its assignment exports contain headers only. The smoke database produced populated exports from mocked successful calculations. Live TollGuru validation and attribution of the historical routing error remain pending. The [offline trace diagnostics](accuracy.md#offline-trace-diagnostics-for-921744111967402-on-2026-12-02) describe the observed sample characteristics.
