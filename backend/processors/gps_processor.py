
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
import sys

from collections import Counter, defaultdict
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

def process_gps(parquet_path, vehicle_id=None):
    """
    Read, validate, deduplicate, sort and analyse GPS data.

    vehicle_id:
        None -> process all vehicles
        String -> process selected vehicle only
    """

    if pq is None:
        raise RuntimeError(
            "pyarrow is not installed. "
            "Run: pip install -r requirements.txt"
        )

    path = Path(parquet_path)

    if not path.is_file():
        raise FileNotFoundError(
            f"GPS Parquet file not found: {parquet_path}"
        )

    parquet_file = pq.ParquetFile(path)

    required = {
        "vehicle_id",
        "timestamp",
        "latitude",
        "longitude"
    }

    available = set(
        parquet_file.schema_arrow.names
    )

    missing = required - available

    if missing:
        raise ValueError(
            "Missing required Parquet columns: "
            + ", ".join(sorted(missing))
        )

    # ----------------------------------------------
    # STEP 1: INITIALIZE TRACKING
    # ----------------------------------------------

    seen = set()
    valid = []

    invalid = []
    duplicates = []
    warnings = []

    previous_input_timestamp = {}

    total_records = 0
    row_number = 0

    out_of_order = 0

    # ----------------------------------------------
    # STEP 2: READ PARQUET IN BATCHES
    # ----------------------------------------------

    for batch in parquet_file.iter_batches(
        batch_size=PARQUET_BATCH_SIZE,
        columns=sorted(required)
    ):

        columns = {
            name: batch.column(name).to_pylist()
            for name in batch.schema.names
        }

        for index in range(batch.num_rows):

            row_number += 1

            raw = {
                name: columns[name][index]
                for name in columns
            }

            # Optional vehicle filter. Keep row numbers
            # referring to original Parquet file positions.
            if vehicle_id is not None:
                raw_id = raw.get("vehicle_id")

                selected_id = (
                    str(raw_id).strip()
                    if raw_id is not None
                    else ""
                )

                if selected_id != vehicle_id:
                    continue

            total_records += 1

            # --------------------------------------
            # Validate and normalize
            # --------------------------------------

            try:
                point = normalize_gps(
                    raw,
                    row_number
                )

                issues = validate_gps(point)

                if issues:
                    invalid.append({
                        "row_number": row_number,
                        "status": "invalid",
                        "message": "; ".join(issues),
                        "record": safe_raw_record(raw)
                    })
                    continue

            except (
                ValueError,
                TypeError,
                OverflowError
            ) as error:

                invalid.append({
                    "row_number": row_number,
                    "status": "invalid",
                    "message": (
                        f"Could not parse GPS record: {error}"
                    ),
                    "record": safe_raw_record(raw)
                })

                continue

            # --------------------------------------
            # Detect out-of-order timestamps
            # --------------------------------------

            current_id = point["vehicle_id"]

            previous = (
                previous_input_timestamp.get(current_id)
            )

            if (
                previous is not None
                and point["timestamp"] < previous
            ):
                out_of_order += 1

            previous_input_timestamp[
                current_id
            ] = point["timestamp"]

            # --------------------------------------
            # Exact duplicate detection
            # --------------------------------------

            fingerprint = (
                point["vehicle_id"],
                point["timestamp"],
                point["latitude"],
                point["longitude"]
            )

            if fingerprint in seen:

                duplicates.append({
                    "row_number": row_number,
                    "status": "duplicate",
                    "message": "Exact duplicate GPS point",
                    "record": public_point(point)
                })

                continue

            seen.add(fingerprint)

            # --------------------------------------
            # Reject zero coordinates
            # --------------------------------------

            if (
                point["latitude"] == 0
                or point["longitude"] == 0
            ):

                invalid.append({
                    "row_number": row_number,
                    "status": "invalid",
                    "message": "Latitude or longitude is zero",
                    "record": public_point(point)
                })
                continue

            valid.append(point)

    # ----------------------------------------------
    # STEP 3: SORT BY VEHICLE AND UTC TIME
    # ----------------------------------------------

    valid.sort(
        key=lambda point: (
            point["vehicle_id"],
            point["timestamp"],
            point["row_number"]
        )
    )

    # ----------------------------------------------
    # STEP 4: DETECT GAPS AND LOCATION JUMPS
    # ----------------------------------------------

    gps_gaps = 0
    suspicious_jumps = 0

    previous_by_vehicle = {}

    for point in valid:

        current_id = point["vehicle_id"]

        previous = previous_by_vehicle.get(
            current_id
        )

        if previous is not None:

            seconds = (
                point["timestamp"]
                - previous["timestamp"]
            ).total_seconds()

            # GPS gap
            if seconds > GAP_THRESHOLD_SECONDS:

                gps_gaps += 1

                warnings.append({
                    "row_number": point["row_number"],
                    "status": "warning",
                    "message": (
                        f"GPS gap of {seconds:.1f} seconds "
                        "after previous point"
                    ),
                    "record": public_point(point)
                })

            # Suspicious movement
            if seconds > 0:

                distance = haversine_km(
                    previous,
                    point
                )

                speed = distance / (
                    seconds / 3600.0
                )

                if speed > MAX_SPEED_KMH:

                    suspicious_jumps += 1

                    warnings.append({
                        "row_number": point["row_number"],
                        "status": "warning",
                        "message": (
                            "Suspicious GPS jump: "
                            f"{speed:.1f} km/h"
                        ),
                        "record": public_point(point)
                    })

        previous_by_vehicle[current_id] = point

    # ----------------------------------------------
    # STEP 5: GENERATE GROUP STATISTICS
    # ----------------------------------------------

    vehicle_counts = Counter()

    daily_counts = defaultdict(Counter)

    intervals = defaultdict(list)

    last_timestamp = {}

    for point in valid:

        current_id = point["vehicle_id"]

        day = (
            point["timestamp"]
            .date()
            .isoformat()
        )

        vehicle_counts[current_id] += 1
        daily_counts[current_id][day] += 1

        previous = last_timestamp.get(
            current_id
        )

        if previous is not None:

            interval = (
                point["timestamp"] - previous
            ).total_seconds()

            if interval >= 0:
                intervals[current_id].append(
                    interval
                )

        last_timestamp[current_id] = (
            point["timestamp"]
        )

    average_intervals = {}

    for current_id, values in intervals.items():

        if values:
            average_intervals[current_id] = (
                sum(values) / len(values)
            )

    dates = {
        point["timestamp"].date().isoformat()
        for point in valid
    }

    # Sorted list allows first and last timestamps
    # to be calculated without another large list.
    if valid:
        earliest = min(
            point["timestamp"]
            for point in valid
        ).isoformat()

        latest = max(
            point["timestamp"]
            for point in valid
        ).isoformat()
    else:
        earliest = None
        latest = None

    # ----------------------------------------------
    # STEP 6: BUILD STATISTICS
    # ----------------------------------------------

    stats = {
        "total_gps_records": total_records,

        "unique_vehicles": len(vehicle_counts),

        "utc_dates": len(dates),

        "valid_gps_records": len(valid),

        "invalid_gps_records": len(invalid),

        "exact_duplicates": len(duplicates),

        "gps_gaps": gps_gaps,

        "suspicious_location_jumps": (
            suspicious_jumps
        ),

        "out_of_order_records": out_of_order,

        "earliest_timestamp": earliest,

        "latest_timestamp": latest,

        "records_per_vehicle": dict(
            vehicle_counts
        ),

        "records_per_vehicle_per_day": {
            current_id: dict(counts)
            for current_id, counts in daily_counts.items()
        },

        "average_sampling_interval_seconds_per_vehicle": (
            average_intervals
        )
    }

    return {
        "valid_points": valid,
        "invalid_points": invalid,
        "duplicate_points": duplicates,
        "warnings": warnings,
        "stats": stats
    }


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
                len(invalid) > ISSUE_SAMPLE_LIMIT
            ),

            "duplicates": (
                len(duplicates) > ISSUE_SAMPLE_LIMIT
            ),

            "warnings": (
                len(warnings) > ISSUE_SAMPLE_LIMIT
            )
        },

        "warning_count": len(warnings),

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

        result = process_gps(
            args.file_path,
            vehicle_id=args.vehicle_id
        )

        # ------------------------------------------
        # RUST BACKEND MODE
        # ------------------------------------------

        if args.jsonl:
            for key, status in (
                ("invalid_points", "rejected"),
                ("duplicate_points", "ignored"),
                ("warnings", "warning"),
            ):
                for issue in result[key]:
                    record = issue.get("record") or {}
                    print(json.dumps({"type": "issue", "data": {
                        "row": issue.get("row_number"),
                        "vehicle_id": issue.get("vehicle_id") or record.get("vehicle_id"),
                        "status": status,
                        "reason": issue.get("message") or issue.get("reason") or key.replace("_", " "),
                    }}))

            for point in result["valid_points"]:
                emit_record(
                    public_point(point)
                )

            emit_report(
                build_import_report(result)
            )

        # ------------------------------------------
        # STANDALONE PYTHON MODE
        # ------------------------------------------

        else:

            print(
                json.dumps(
                    build_full_report(result),
                    indent=2,
                    allow_nan=False
                )
            )

    except Exception as error:

        print(
            f"GPS processor error: {error}",
            file=sys.stderr
        )

        sys.exit(1)


if __name__ == "__main__":
    main()
