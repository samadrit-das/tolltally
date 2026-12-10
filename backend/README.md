# TollTally — Hybrid Rust + Python processors

## Architecture

- `src/main.rs` is the Rust entry point and process router.
- `processors/vehicles_processor.py` reads and validates vehicle CSV data.
- `processors/gps_processor.py` reads and validates GPS Parquet data.
- Python processors print JSON reports to standard output.
- No database, REST API, authentication, or TollGuru integration is included.

## Requirements

- Rust stable toolchain
- Python 3.10 or newer
- Python package `pyarrow`

Install Python dependency:

```powershell
python -m pip install -r requirements.txt
```

## Run

From the project root:

```powershell
cargo run -- data/vehicles.csv data/gps_data.parquet
```

You can also run each processor separately:

```powershell
python processors/vehicles_processor.py data/vehicles.csv
python processors/gps_processor.py data/gps_data.parquet
```

## Tests / checks

```powershell
python -m py_compile processors/vehicles_processor.py processors/gps_processor.py
```

The Rust launcher uses only the Rust standard library. It still needs a working Windows Rust linker (MSVC Build Tools or a configured GNU toolchain) to compile.

## Important schema note

The vehicle processor requires `vehicle_id` and preserves all other CSV columns. It validates axle count only when an axle-count column is present. It deliberately does not invent required optional fields or supported vehicle types.

The GPS processor requires `vehicle_id`, `timestamp`, `latitude`, and `longitude`. Naive timestamps are treated as UTC because that is the stated input contract. Parquet data is read in Arrow batches of 1,024 rows; the cleaned records and report are then held in memory for sorting and analysis.

## Future backend integration

Keep the Python scripts as independent processing programs. The Rust backend can invoke them through `std::process::Command`, capture their JSON output, and pass the decoded results to a separate persistence layer later. Do not add database code to these processors.
