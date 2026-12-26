# TollTally

TollTally imports vehicle CSVs and GPS Parquet files, detects trips with the existing Day 2 Python engine, and calculates tolls per trip. Axum writes the canonical results to MongoDB and serves the dashboard APIs.

For invoice reconciliation, start with [how TollMatch splits trips and checks invoices](docs/tollmatch-transaction-walkthrough.md). See the [data-flow diagram](docs/architecture/tollmatch-architecture.md), [codebase guide](docs/tollmatch-codebase-guide.md), and [runbook](docs/tollmatch-runbook.md) for implementation and operations.

## Docker Compose

Prerequisites are Docker Desktop or Docker Engine with the Compose plugin and, for paid calculations, TollGuru GPS Tracks credentials. From the repository root:

```powershell
docker compose up --build
```

The API listens on `http://127.0.0.1:8080`. MongoDB is published on loopback port 27017 and uses the named `mongo_data` volume. Put input files in `data/`. Inside the backend container they are under `/data`. Run `docker compose --profile frontend up --build` to start the Next.js app with live data at `http://localhost:3000`.

If port 8080 is in use, set `$env:TOLLTALLY_API_PORT = '8081'` before running Compose, then use port 8081 in API URLs.

## Frontend development

From `frontend/`, run the commands below with the backend running.

```powershell
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm ci
npm run dev
```

`NEXT_PUBLIC_API_BASE_URL` defaults to `http://localhost:8080/api`. Update `.env.local` if the backend uses a different URL. Set `NEXT_PUBLIC_DATA_SOURCE=mock` locally or `TOLLTALLY_FRONTEND_DATA_SOURCE=mock` in Compose to open the demo.

Use **Data Imports** for CSV and Parquet imports, trip detection, and toll processing. In live mode, **Vehicle Settings** edits imported configurations and opens each vehicle’s **Vehicle 360°** profile. **Toll Explorer** browses trips by UTC date or vehicle. **Reports** downloads the API's CSV files for the selected dates and vehicle. The Day 3 route strategy analysis remains available through `/api/day3/analyze`.

## Host development

Install Rust/Cargo and Python 3. Start MongoDB with `docker compose up -d mongodb`, then from `backend/`:

```powershell
python -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
cargo run --bin tolltally
```

Set `PYTHON_COMMAND=.venv/Scripts/python.exe` for this Windows virtual environment. `PYTHON_BIN`, if set, takes precedence. For a system interpreter or a running Compose backend use `python`. Start the host backend from `backend/` so the processor paths resolve. `cargo run --bin init_db` also creates the collections and indexes separately.

| Environment variable | Default or purpose |
| --- | --- |
| `MONGO_URI`, `MONGO_DB` | `mongodb://localhost:27017`, `tolltally` |
| `HOST`, `PORT` | `127.0.0.1`, `8080` on the host |
| `TOLLGURU_API_URL`, `TOLLGURU_API_KEY` | Configured GPS Tracks CSV endpoint and secret key |
| `PYTHON_COMMAND`, `PYTHON_BIN` | Python executable |
| `IMPORT_DIR`, `UPLOAD_DIR` | Allowed server-path root (`../data` on host) and temporary upload directory |
| `CORS_ORIGINS` | Comma-separated allowed browser origins, defaults to localhost and 127.0.0.1 on port 3000 |
| `DAY3_MAX_CALLS`, `DAY3_RETRY_ATTEMPTS` | Day 3 upstream attempt budget (80) and maximum attempts per segment (2) |
| `DAY3_DEBUG_SEGMENTS_DIR`, `DAY3_RESULTS_DIR` | Optional GPS trace diagnostics and experimental reports |

Keep `.env` local. Imports, trip detection, dashboard reads, and exports can run without TollGuru credentials. The API uses a local development access model. Keep it on loopback unless you add authentication and restrict access to import and paid processing.

## Run the pipeline

Supply existing files and a vehicle/date present in the GPS data. Change the file paths to `/data/...` when using Compose.

```powershell
$api = 'http://127.0.0.1:8080'
Invoke-RestMethod "$api/api/import/vehicles" -Method Post -ContentType 'application/json' -Body '{"file_path":"../data/vehicles.csv","batch_size":500}'
Invoke-RestMethod "$api/api/import/gps" -Method Post -ContentType 'application/json' -Body '{"file_path":"../data/gps_2026-12.parquet","batch_size":500}'
Invoke-RestMethod "$api/api/trips/detect" -Method Post -ContentType 'application/json' -Body '{"vehicles":"921744111967402","date":"2026-12-02","min_trip_km":1.0}'
# Paid call. The budget includes retries.
Invoke-RestMethod "$api/api/tolls/process" -Method Post -ContentType 'application/json' -Body '{"vehicles":"921744111967402","date":"2026-12-02","max_calls":3}'
Invoke-RestMethod "$api/api/summary?from=2026-12-01&to=2026-12-10"
```

Browser uploads send multipart form data with one `file` field to `/api/import/upload/vehicles` (up to 64 MiB) or `/api/import/upload/gps` (up to 500 MiB on the local API). Pass the browser's `FormData` directly to `fetch` so it adds the multipart boundary.

```powershell
# From the repository root with the backend running
python backend/export_results.py
```

This writes the three assignment CSVs to `results/`. They contain completed canonical trips and their tolls. See the [API contract](docs/api.md), [database schema](docs/database.md), [pipeline](docs/pipeline.md), [accuracy notes](docs/accuracy.md), and [verification report](docs/backend-verification.md).

## Verify locally

```powershell
cd backend
cargo check --locked
cargo test --locked --all-features
cargo test --locked --all-features --test explorer -- --ignored
cargo build --locked --all-features --bins
python -B -m unittest discover -s tests -p 'test_*.py' -v
python -B tests/smoke.py --binary target/debug/tolltally.exe --lambda-binary target/debug/tolltally-lambda.exe --init-binary target/debug/init_db.exe --sample-dir ../data
```

The smoke test uses a uniquely named database in the local MongoDB container and a loopback TollGuru stub. Pass `--mongo-container` and `--mongo-uri` for a different local container. On Linux omit `.exe`. The Lambda smoke test submits an API Gateway HTTP v2 event through a local Runtime API stub.

### Cargo Lambda

With [Cargo Lambda](https://www.cargo-lambda.info/commands/watch.html) installed, start MongoDB, run from `backend/`, and use:

```powershell
cargo lambda watch --features lambda
Invoke-RestMethod 'http://localhost:9000/lambda-url/tolltally-lambda/api/processing/status'
```

The Lambda and native binaries serve the same Axum router. To run the processing routes in a deployed Lambda, the runtime also needs Python, PyArrow, the processor files, writable temporary storage and MongoDB connectivity.

### Troubleshooting

- **Bind or MongoDB error.** Use either the Compose backend or the native server on port 8080. Check `docker compose ps` and `docker compose logs mongodb backend`. Inspect existing duplicates before repairing a unique-index conflict.
- **Import failed.** Verify the configured Python command, PyArrow install, input format, and path relative to the running server. Read `GET /api/import/reports` for the rejection report and import ID.
- **TollGuru routing failure.** Check the trip's stored error and run the selected vehicle/day through Day 3 with a budget. Segment diagnostics and exact failed CSVs are described in the [accuracy notes](docs/accuracy.md).
- **Summary cost is null.** Read `totals_by_currency` when multiple currencies are present. A trip with failed or pending calculation also uses null cost.
