# TollTally — GPS Toll Processing Backend

TollTally is a fleet GPS-processing project that imports vehicle and GPS datasets, validates GPS data, sends eligible GPS tracks to the TollGuru API, and stores API results in MongoDB. A Next.js dashboard can consume the backend data as the frontend is connected.

> **Current project status:** The Rust backend, Python processors, MongoDB import pipeline, and TollGuru request integration are implemented. TollGuru routing requests are still being validated; an HTTP 500 `ROUTING_ERROR` can occur for some GPS tracks. Trip segmentation, toll extraction, and frontend integration are not yet complete.

## Tech stack

- **Backend:** Rust, Axum, Tokio, MongoDB Rust driver, Reqwest
- **Data processing:** Python (CSV and Parquet processors)
- **Database:** MongoDB (run locally with Docker)
- **Frontend:** Next.js (separate frontend; backend connection in progress)
- **External API:** TollGuru GPS Tracks API

## Project structure

```text
TollTally-proj/
├── backend/
│   ├── processors/
│   │   ├── vehicles_processor.py
│   │   ├── gps_processor.py
│   │   └── stream_parquet.py       # older helper, if retained
│   ├── src/
│   │   ├── main.rs
│   │   ├── db_init.rs
│   │   ├── import_routes.rs
│   │   ├── toll_routes.rs
│   │   └── bin/
│   │       └── init_db.rs
│   ├── Cargo.toml
│   ├── requirements.txt
│   └── .env                     # create locally; do not commit
├── data/                        # supplied CSV / Parquet input files
├── docs/
│   ├── data-check.md
│   └── tolltally-notes.md
├── results/
└── updates/
    └── day-1.md
```

## Prerequisites

Install:

1. [Rust and Cargo](https://rustup.rs/)
2. [Python 3](https://www.python.org/downloads/) (available as `python` in your terminal)
3. [Docker Desktop](https://www.docker.com/products/docker-desktop/)
4. A TollGuru API key and the project-provided GPS Tracks endpoint URL

The commands below target **Windows PowerShell**, from the repository root, unless otherwise specified.

## 1. Start MongoDB

Start Docker Desktop, then create the local MongoDB container:

```powershell
docker run -d --name tolltally-mongo -p 27017:27017 mongo:7
```

If the container already exists, start it instead:

```powershell
docker start tolltally-mongo
```

Confirm it is running:

```powershell
docker ps
```

The project uses:

- MongoDB URI: `mongodb://localhost:27017`
- Database: `tolltally`
- Collections: `vehicles`, `gps_points`, `trips`, `tolls`, `api_responses`, `import_reports`

> This local Docker setup has **no authentication** and is intended only for development. Do not expose port 27017 to public networks.

## 2. Configure the backend

Open PowerShell in the backend directory:

```powershell
cd backend
```

Create `backend/.env`:

```dotenv
MONGO_URI=mongodb://localhost:27017
MONGO_DB=tolltally
HOST=0.0.0.0
PORT=8080

# Use the actual endpoint provided for this challenge.
TOLLGURU_API_URL=https://YOUR_TOLLGURU_GPS_TRACKS_ENDPOINT
TOLLGURU_API_KEY=YOUR_API_KEY

PYTHON_COMMAND=python
IMPORT_BATCH_SIZE=500
```

**Important:** Do not commit `.env`, API keys, or private datasets to Git. The TollGuru endpoint may be different from the public API endpoints: use the exact URL supplied with the challenge.

## 3. Install Python dependencies

Still inside `backend/`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If you use the virtual environment, set the Python command in `.env` to its executable path:

```dotenv
PYTHON_COMMAND=.venv/Scripts/python.exe
```

Alternatively, leave `PYTHON_COMMAND=python` if the virtual environment is activated **before starting the Rust server**.

The processors handle vehicle CSV files and GPS Parquet datasets. Keep the original input data in the repository's `data/` directory.

## 4. Build and start the Rust API

From `backend/`:

```powershell
cargo build
cargo run --bin tolltally
```

The server should be accessible at:

```text
http://localhost:8080
```

Database initialization and index creation are part of the server setup. A separate `src/bin/init_db.rs` utility is also present if you need to inspect or run database initialization separately; its exact Cargo binary name depends on `Cargo.toml`.

> Run all API requests below **after** the Rust server has started. Paths supplied in import requests are resolved relative to the server process's working directory (`backend/` in this guide).

## 5. Import vehicle data

Place the supplied vehicle CSV file in `data/` (adjust the filename below to match your file).

**Endpoint:** `POST /api/import/vehicles`

PowerShell:

```powershell
$body = @{
    file_path = "../data/vehicles.csv"
    batch_size = 500
} | ConvertTo-Json

Invoke-RestMethod `
    -Uri "http://localhost:8080/api/import/vehicles" `
    -Method Post `
    -ContentType "application/json" `
    -Body $body
```

The vehicle processor validates rows, normalizes supported fields, detects exact duplicates, and reports conflicting vehicle records. The importer writes valid vehicle records into MongoDB and records import statistics.

## 6. Import GPS data

Place your GPS Parquet file in `data/` and adjust the filename accordingly.

**Endpoint:** `POST /api/import/gps`

```powershell
$body = @{
    file_path = "../data/gps_data.parquet"
    batch_size = 500
} | ConvertTo-Json

Invoke-RestMethod `
    -Uri "http://localhost:8080/api/import/gps" `
    -Method Post `
    -ContentType "application/json" `
    -Body $body
```

You can optionally filter to a specific vehicle during import:

```json
{
  "file_path": "../data/gps_data.parquet",
  "batch_size": 500,
  "vehicle_id": "900727225836562"
}
```

The GPS processor checks timestamps and coordinates, removes exact duplicate points, and reports data-quality warnings such as GPS gaps, out-of-order records, and suspicious location jumps. Import reports are stored in `import_reports`.

**Note:** Import requests currently provide a filesystem `file_path`; they are not browser-based file uploads.

## 7. Request a toll calculation

**Endpoint:** `POST /api/tollguru/calculate`

For one vehicle and date:

```powershell
$body = @{
    vehicles = "900727225836562"
    date = "2026-12-01"
    max_calls = 1
} | ConvertTo-Json

Invoke-RestMethod `
    -Uri "http://localhost:8080/api/tollguru/calculate" `
    -Method Post `
    -ContentType "application/json" `
    -Body $body
```

Request shape:

```json
{
  "vehicles": "900727225836562",
  "date": "2026-12-01",
  "max_calls": 1
}
```

- `vehicles`: a comma-separated set of vehicle IDs, or `"all"`
- `date`: optional UTC date in `YYYY-MM-DD` format
- `max_calls`: optional maximum number of **outbound TollGuru requests** (default: `1`)

The backend reads that vehicle's GPS points from MongoDB in time order and forms a CSV request body:

```csv
latitude,longitude,timestamp
41.669417,-87.747620,2026-12-01T12:58:58Z
41.669403,-87.747527,2026-12-01T12:59:03Z
```

It then calls TollGuru with `Content-Type: text/csv`, an `x-api-key` header, a vehicle configuration query parameter, and `mapProvider=osrm`. Successful responses are cached using the vehicle ID, day and GPS payload hash, and stored in `api_responses`.

The current code performs a **minimum 1 km cumulative GPS movement check** before sending the request. This is an initial heuristic: GPS drift can overstate movement, and the limit is not a guaranteed TollGuru requirement. A day may contain multiple trips; toll-aware trip splitting is still pending.

### Possible response statuses

```json
{
  "api_calls": 0,
  "results": [
    {
      "vehicle_id": "900727225836562",
      "date": "2026-12-01",
      "status": "insufficient_movement",
      "details": "GPS movement 0.420 km is below the minimum 1 km threshold"
    }
  ]
}
```

Other per-vehicle statuses include `completed`, `cached`, and `failed`. The sample above is illustrative, not a recorded API result.

> **Caution:** `max_calls` limits calls to TollGuru, not necessarily the number of vehicle/day groups examined. Avoid sending `"vehicles":"all"` until the data and API request format have been validated.

## 8. Inspect MongoDB

You can inspect the `tolltally` database using MongoDB Compass or `mongosh`. For example, in MongoDB Compass:

1. Connect to `mongodb://localhost:27017`.
2. Open the `tolltally` database.
3. Inspect `vehicles` and `gps_points` after importing.
4. Inspect `import_reports` for data-quality statistics and import results.
5. Inspect `api_responses` after a successful TollGuru call.

The `trips` and `tolls` collections are planned for normalized trip and toll records; they are not yet populated by the current TollGuru response-saving path.

## Troubleshooting

| Problem | What to check |
|---|---|
| `Connection refused` for MongoDB | Docker Desktop and the `tolltally-mongo` container are running; port `27017` is available. |
| Python processor cannot start | `PYTHON_COMMAND` points to the correct Python executable; dependencies from `requirements.txt` are installed. |
| Input file not found | `file_path` is relative to `backend/`, e.g. `../data/vehicles.csv`; filename matches the actual dataset. |
| Rust compile error | Run `cargo build` from `backend/` and verify the project dependencies in `Cargo.toml`. |
| `UNSUPPORTED_MAP_PROVIDER` (400) | Ensure the request includes **exactly one** `mapProvider=osrm` query parameter. The endpoint has rejected an omitted provider despite documentation marking it optional. |
| `ROUTING_ERROR` (500) | Confirm GPS points describe a plausible road journey, are timestamp-ordered, and use an accepted vehicle configuration. This error may also come from the routing service; a specific cause is not yet confirmed. |
| `insufficient_movement` | The calculated cumulative GPS distance is below 1 km; no TollGuru API call is made. |
| `cached` | A successful response already exists for the same vehicle, date and CSV payload hash. |

## Current limitations and next steps

- Validate a successful GPS Tracks API request using a known-good journey and supported vehicle configuration.
- Confirm full dataset measurements in `docs/data-check.md`.
- Implement trip segmentation while ensuring ticket-toll entry and exit remain in one journey.
- Parse TollGuru responses into normalized trips, toll transactions and summaries.
- Compare one vehicle/day's calculated tolls against the existing dashboard.
- Integrate backend endpoints with the Next.js frontend.
- Consider asynchronous TollGuru mode (`isAsync=true`) for large GPS tracks; this requires saving `requestId` and retrieving completed results separately.

## Development notes

- The Python processors are separate from the Rust backend, so data normalization can be tested independently.
- Re-importing identical records is designed to be idempotent via MongoDB upserts and indexes.
- Keep actual API keys and fleet GPS data private.
- See `updates/day-1.md` for implementation progress, `docs/tolltally-notes.md` for product observations, and `docs/data-check.md` for data-quality findings.
