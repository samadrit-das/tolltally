
"""
TollTally GPS Parquet Processor

Features:
- Read GPS data from Parquet
- Validate vehicle IDs, timestamps and coordinates
- Remove exact duplicate GPS points
- Detect out-of-order timestamps
- Detect GPS gaps longer than 5 minutes
- Detect suspicious speeds above 160 km/h
- Group points by vehicle and UTC date
- Generate detailed processing statistics
- Filter by vehicle ID when requested
- Produce JSONL output for the Rust backend
- Run independently without MongoDB
"""

import argparse
import json
import math
import pickle
import sqlite3
import sys
import tempfile

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

try:
    import pyarrow.parquet as pq
except ImportError:
    pq = None


GAP_THRESHOLD_SECONDS = 300
MAX_SPEED_KMH = 160.0
PARQUET_BATCH_SIZE = 4096
ISSUE_SAMPLE_LIMIT = 100


# --------------------------------------------------
# JSONL COMMUNICATION WITH RUST
# --------------------------------------------------

def emit_record(record):
    print(
        json.dumps({
            "type": "record",
            "data": record
        }, allow_nan=False),
        flush=True
    )


def emit_report(report):
    print(
        json.dumps({
            "type": "report",
            "data": report
        }, allow_nan=False),
        flush=True
    )


# --------------------------------------------------
# TIMESTAMP NORMALIZATION
# --------------------------------------------------

def parse_timestamp(value):
    """
    Convert Parquet or ISO-8601 timestamp into UTC.
    Naive timestamps are assumed to represent UTC.
    """

    if isinstance(value, datetime):
        parsed = value

    elif isinstance(value, str):
        text = value.strip()

        if not text:
            raise ValueError("timestamp is empty")

        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00")
        )

    else:
        raise ValueError(
            "timestamp must be a datetime or ISO-8601 string"
        )

    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=timezone.utc
        )

    return parsed.astimezone(timezone.utc)


# --------------------------------------------------
# NORMALIZE GPS RECORD
# --------------------------------------------------

def normalize_gps(raw, row_number):

    raw_vehicle = raw.get("vehicle_id")

    vehicle_id = (
        str(raw_vehicle).strip()
        if raw_vehicle is not None
        else ""
    )

    timestamp = parse_timestamp(
        raw.get("timestamp")
    )

    latitude = float(
        raw.get("latitude")
    )

    longitude = float(
        raw.get("longitude")
    )

    return {
        "row_number": row_number,
        "vehicle_id": vehicle_id,
        "timestamp": timestamp,
        "latitude": latitude,
        "longitude": longitude
    }


# --------------------------------------------------
# VALIDATE GPS RECORD
# --------------------------------------------------

def validate_gps(point):

    problems = []

    if not point["vehicle_id"]:
        problems.append(
            "vehicle_id is missing or empty"
        )

    latitude = point["latitude"]
    longitude = point["longitude"]

    if (
        not math.isfinite(latitude)
        or not -90 <= latitude <= 90
    ):
        problems.append(
            "latitude must be finite and between -90 and 90"
        )

    if (
        not math.isfinite(longitude)
        or not -180 <= longitude <= 180
    ):
        problems.append(
            "longitude must be finite and between -180 and 180"
        )

    return problems


# --------------------------------------------------
# HAVERSINE DISTANCE
# --------------------------------------------------

def haversine_km(first, second):
    """
    Calculate approximate great-circle distance
    between two GPS points in kilometres.
    """

    radius_km = 6371.0

    lat1 = math.radians(
        first["latitude"]
    )

    lat2 = math.radians(
        second["latitude"]
    )

    delta_lat = math.radians(
        second["latitude"] - first["latitude"]
    )

    delta_lon = math.radians(
        second["longitude"] - first["longitude"]
    )

    value = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin(delta_lon / 2) ** 2
    )

    return (
        2 * radius_km
        * math.asin(math.sqrt(min(1.0, value)))
    )


# --------------------------------------------------
# SERIALIZABLE GPS POINT
# --------------------------------------------------

def public_point(point):
    """
    Convert internal GPS point into a JSON-compatible
    record for Rust and standalone reports.
    """

    return {
        "vehicle_id": point["vehicle_id"],
        "timestamp": (
            point["timestamp"]
            .isoformat()
            .replace("+00:00", "Z")
        ),
        "latitude": point["latitude"],
        "longitude": point["longitude"],
        "source_row": point["row_number"]
    }


def safe_raw_record(raw):
    """
    Convert problematic input values into JSON-safe
    values for issue reporting.
    """

    result = {}

    for key, value in raw.items():
        if isinstance(value, datetime):
            result[key] = value.isoformat()
        elif isinstance(value, float) and not math.isfinite(value):
            result[key] = str(value)
        elif value is None or isinstance(
            value, (str, int, float, bool)
        ):
            result[key] = value
        else:
            result[key] = str(value)

    return result


# --------------------------------------------------
# MAIN GPS PROCESSING LOGIC
# --------------------------------------------------

def process_gps(parquet_path, vehicle_id=None, *, jsonl=False):
    """Validate and sort GPS points, spilling backend imports to temporary disk."""
    if pq is None:
        raise RuntimeError("pyarrow is not installed. Run: pip install -r requirements.txt")

    path = Path(parquet_path)
    if not path.is_file():
        raise FileNotFoundError(f"GPS Parquet file not found: {parquet_path}")

    with tempfile.TemporaryDirectory(prefix="tolltally-gps-") as directory:
        database = Path(directory) / "points.sqlite" if jsonl else ":memory:"
        with closing(sqlite3.connect(database)) as points:
            return read_gps(path, vehicle_id, jsonl, points)


def read_gps(path, vehicle_id, jsonl, points):
    with pq.ParquetFile(path) as parquet_file:
        required = {"vehicle_id", "timestamp", "latitude", "longitude"}
        missing = required - set(parquet_file.schema_arrow.names)
        if missing:
            raise ValueError("Missing required Parquet columns: " + ", ".join(sorted(missing)))

        # The primary key supports both exact deduplication and a sorted scan.
        # Keep the original timestamp object for Parquet nanosecond precision.
        points.execute("""
            CREATE TABLE gps (
                vehicle_id TEXT, timestamp TEXT, latitude REAL, longitude REAL,
                row_number INTEGER, original_timestamp BLOB,
                PRIMARY KEY (vehicle_id, timestamp, latitude, longitude)
            ) WITHOUT ROWID
        """)
        points.execute("PRAGMA temp_store = FILE")
        issues = {"invalid_points": [], "duplicate_points": [], "warnings": []}
        issue_counts = Counter()
        statuses = {"invalid_points": "rejected", "duplicate_points": "ignored", "warnings": "warning"}

        def record_issue(kind, row_number, message, record):
            issue_counts[kind] += 1
            if not jsonl or len(issues[kind]) < ISSUE_SAMPLE_LIMIT:
                issues[kind].append({
                    "row_number": row_number,
                    "status": {"invalid_points": "invalid", "duplicate_points": "duplicate", "warnings": "warning"}[kind],
                    "message": message,
                    "record": record,
                })
            if jsonl:
                print(json.dumps({"type": "issue", "data": {
                    "row": row_number, "vehicle_id": record.get("vehicle_id"),
                    "status": statuses[kind], "reason": message,
                }}))

        previous_input = {}
        row_number = total_records = out_of_order = 0
        insert = points.cursor()
        for batch in parquet_file.iter_batches(
            batch_size=PARQUET_BATCH_SIZE, columns=sorted(required), use_threads=False
        ):
            for raw in batch.to_pylist():
                row_number += 1
                raw_id = raw["vehicle_id"]
                if vehicle_id is not None and (str(raw_id).strip() if raw_id is not None else "") != vehicle_id:
                    continue
                total_records += 1

                try:
                    point = normalize_gps(raw, row_number)
                    problems = validate_gps(point)
                except (ValueError, TypeError, OverflowError) as error:
                    problems = [f"Could not parse GPS record: {error}"]
                if problems:
                    record_issue("invalid_points", row_number, "; ".join(problems), safe_raw_record(raw))
                    continue

                current_id = point["vehicle_id"]
                timestamp = point["timestamp"]
                previous = previous_input.get(current_id)
                if previous is not None and timestamp < previous:
                    out_of_order += 1
                previous_input[current_id] = timestamp

                latitude, longitude = point["latitude"], point["longitude"]
                # Without the UTC suffix, ISO text sorts whole seconds before fractions.
                sort_time = timestamp.isoformat().removesuffix("+00:00")
                insert.execute("INSERT OR IGNORE INTO gps VALUES (?, ?, ?, ?, ?, ?)", (
                    current_id, sort_time, latitude, longitude, row_number, pickle.dumps(timestamp),
                ))
                if insert.rowcount == 0:
                    record_issue("duplicate_points", row_number, "Exact duplicate GPS point", public_point(point))
                elif latitude == 0 or longitude == 0:
                    record_issue("invalid_points", row_number, "Latitude or longitude is zero", public_point(point))
            points.commit()

    valid = []
    vehicle_counts = Counter()
    daily_counts = defaultdict(Counter)
    interval_totals = Counter()
    interval_counts = Counter()
    dates = set()
    earliest = latest = previous = None
    gps_gaps = suspicious_jumps = 0
    for current_id, lat, lon, row, timestamp_blob in points.execute("""
        SELECT vehicle_id, latitude, longitude, row_number, original_timestamp
        FROM gps WHERE latitude != 0 AND longitude != 0
        ORDER BY vehicle_id, timestamp, row_number
    """):
        timestamp = pickle.loads(timestamp_blob)
        point = {
            "vehicle_id": current_id, "timestamp": timestamp, "latitude": lat,
            "longitude": lon, "row_number": row,
        }
        if previous is not None and previous["vehicle_id"] == current_id:
            seconds = (timestamp - previous["timestamp"]).total_seconds()
            interval_totals[current_id] += seconds
            interval_counts[current_id] += 1
            if seconds > GAP_THRESHOLD_SECONDS:
                gps_gaps += 1
                record_issue("warnings", row, f"GPS gap of {seconds:.1f} seconds after previous point", public_point(point))
            if seconds > 0:
                speed = haversine_km(previous, point) / (seconds / 3600.0)
                if speed > MAX_SPEED_KMH:
                    suspicious_jumps += 1
                    record_issue("warnings", row, f"Suspicious GPS jump: {speed:.1f} km/h", public_point(point))
        previous = point

        day = timestamp.date().isoformat()
        dates.add(day)
        vehicle_counts[current_id] += 1
        daily_counts[current_id][day] += 1
        earliest = timestamp if earliest is None else min(earliest, timestamp)
        latest = timestamp if latest is None else max(latest, timestamp)
        if jsonl:
            emit_record(public_point(point))
        else:
            valid.append(point)

    result = {
        "valid_points": valid,
        **issues,
        "stats": {
            "total_gps_records": total_records,
            "unique_vehicles": len(vehicle_counts),
            "utc_dates": len(dates),
            "valid_gps_records": sum(vehicle_counts.values()),
            "invalid_gps_records": issue_counts["invalid_points"],
            "exact_duplicates": issue_counts["duplicate_points"],
            "gps_gaps": gps_gaps,
            "suspicious_location_jumps": suspicious_jumps,
            "out_of_order_records": out_of_order,
            "earliest_timestamp": earliest.isoformat() if earliest is not None else None,
            "latest_timestamp": latest.isoformat() if latest is not None else None,
            "records_per_vehicle": dict(vehicle_counts),
            "records_per_vehicle_per_day": {key: dict(counts) for key, counts in daily_counts.items()},
            "average_sampling_interval_seconds_per_vehicle": {
                key: interval_totals[key] / count for key, count in interval_counts.items()
            },
        },
    }
    if jsonl:
        emit_report(build_import_report(result))
    return result


# --------------------------------------------------
# COMPACT REPORT FOR MONGODB
# --------------------------------------------------

def build_import_report(result):
    """
    Keep full numeric statistics and limited issue
    samples to avoid oversized MongoDB documents.
    """

    invalid = result["invalid_points"]
    duplicates = result["duplicate_points"]
    warnings = result["warnings"]
    stats = result["stats"]
    warning_count = stats["gps_gaps"] + stats["suspicious_location_jumps"]

    return {
        "stats": result["stats"],

        "issues": {
            "invalid": invalid[:ISSUE_SAMPLE_LIMIT],

            "duplicates": (
                duplicates[:ISSUE_SAMPLE_LIMIT]
            ),

            "warnings": (
                warnings[:ISSUE_SAMPLE_LIMIT]
            )
        },

        "issue_samples_truncated": {
            "invalid": (
                stats["invalid_gps_records"] > ISSUE_SAMPLE_LIMIT
            ),

            "duplicates": (
                stats["exact_duplicates"] > ISSUE_SAMPLE_LIMIT
            ),

            "warnings": (
                warning_count > ISSUE_SAMPLE_LIMIT
            )
        },

        "warning_count": warning_count,

        "processing_configuration": {
            "gap_threshold_seconds": (
                GAP_THRESHOLD_SECONDS
            ),

            "max_speed_kmh": MAX_SPEED_KMH,

            "parquet_batch_size": (
                PARQUET_BATCH_SIZE
            )
        }
    }


# --------------------------------------------------
# STANDALONE FULL REPORT
# --------------------------------------------------

def build_full_report(result):
    """
    Preserve the original standalone output format.
    """

    grouped = defaultdict(
        lambda: defaultdict(list)
    )

    public_points = []

    for point in result["valid_points"]:

        clean_point = public_point(point)

        public_points.append(clean_point)

        current_id = point["vehicle_id"]

        day = (
            point["timestamp"]
            .date()
            .isoformat()
        )

        grouped[current_id][day].append(
            clean_point
        )

    return {
        "valid_points": public_points,

        "invalid_points": result["invalid_points"],

        "duplicate_points": result["duplicate_points"],

        "warnings": result["warnings"],

        "grouped_by_vehicle_and_day": {
            current_id: dict(days)
            for current_id, days in grouped.items()
        },

        "stats": result["stats"]
    }


# --------------------------------------------------
# MAIN FUNCTION
# --------------------------------------------------

def main():

    parser = argparse.ArgumentParser(
        description="TollTally GPS Parquet Processor"
    )

    parser.add_argument(
        "file_path",
        help="Path to GPS Parquet file"
    )

    parser.add_argument(
        "--jsonl",
        action="store_true",
        help="Output cleaned records and report for Rust"
    )

    parser.add_argument(
        "--vehicle-id",
        default=None,
        help="Filter by vehicle ID; default processes all"
    )

    args = parser.parse_args()

    try:

        result = process_gps(args.file_path, vehicle_id=args.vehicle_id, jsonl=args.jsonl)
        if not args.jsonl:
            print(json.dumps(build_full_report(result), indent=2, allow_nan=False))

    except Exception as error:

        print(
            f"GPS processor error: {error}",
            file=sys.stderr
        )

        sys.exit(1)


if __name__ == "__main__":
    main()
