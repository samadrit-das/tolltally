
"""
TollTally Vehicle CSV Processor

Features:
- Read vehicles.csv
- Normalize vehicle configurations
- Validate vehicle IDs and axle counts
- Detect exact duplicates
- Detect conflicting vehicle configurations
- Exclude invalid/conflicting records
- Generate preprocessing statistics
- Support individual vehicle filtering
- Support JSONL output for Rust backend
- Work independently without MongoDB
"""

import argparse
import csv
import json
import re
import sys

from collections import Counter
from pathlib import Path


# --------------------------------------------------
# JSONL COMMUNICATION WITH RUST
# --------------------------------------------------

def emit_record(record):
    """Send one cleaned vehicle record to Rust."""
    print(
        json.dumps({
            "type": "record",
            "data": record
        }, allow_nan=False),
        flush=True
    )


def emit_report(report):
    """Send the final preprocessing report to Rust."""
    print(
        json.dumps({
            "type": "report",
            "data": report
        }, allow_nan=False),
        flush=True
    )


# --------------------------------------------------
# NORMALIZE VEHICLE INFORMATION
# --------------------------------------------------

def normalize_vehicle(record):
    """
    Trim values and normalize known vehicle labels.

    Vehicle IDs are preserved as strings.
    """

    normalized = {}

    for key, value in record.items():
        clean_key = key.strip()

        if isinstance(value, str):
            normalized[clean_key] = value.strip()
        else:
            normalized[clean_key] = value

    known_labels = {
        "truck": "truck",
        "lorry": "truck",
        "bus": "bus",
        "car": "car",
        "van": "van",
        "motorcycle": "motorcycle",
    }

    for key in list(normalized):
        lower_key = key.lower()
        value = normalized[key]

        if lower_key in (
            "vehicle_type",
            "vehicle_class",
            "type",
            "class"
        ):
            if isinstance(value, str):
                normalized[key] = known_labels.get(
                    value.lower(),
                    value
                )

        if lower_key in (
            "axle_configuration",
            "axle_config"
        ):
            if isinstance(value, str):
                normalized[key] = re.sub(r"\s+", "", value)

    fields = {key.lower(): value for key, value in normalized.items()}
    vehicle_type = next((fields.get(key) for key in ("vehicle_type", "vehicle_class", "type", "class")
                         if fields.get(key)), None)
    if vehicle_type:
        normalized["vehicle_type"] = vehicle_type
    axle_count = next((fields[key] for key in ("axle_count", "number_of_axles", "axles")
                       if fields.get(key)), None)
    if axle_count is None and vehicle_type:
        match = re.search(r"\b(\d+)\s*[-_]?\s*axles?", vehicle_type, re.IGNORECASE)
        axle_count = match.group(1) if match else None
    if axle_count is not None:
        try:
            normalized["axle_count"] = int(axle_count)
        except ValueError:
            normalized["axle_count"] = axle_count

    return normalized


# --------------------------------------------------
# VALIDATE VEHICLE RECORD
# --------------------------------------------------

def validate_vehicle(record, row_number):
    """
    Validate required vehicle information.

    Returns a list of validation issues.
    """

    issues = []

    vehicle_id = record.get("vehicle_id", "")

    if not isinstance(vehicle_id, str) or not vehicle_id.strip():
        issues.append("vehicle_id is missing or empty")
    if not record.get("vehicle_type"):
        issues.append("vehicle_type is missing or empty")

    for key, value in record.items():

        if key.lower() in (
            "axle_count",
            "number_of_axles"
        ):
            if value:
                try:
                    count = int(value)

                    if count <= 0:
                        issues.append(
                            f"{key} must be a positive integer"
                        )

                except (ValueError, TypeError):
                    issues.append(
                        f"{key} must be a whole number"
                    )

    return issues


# --------------------------------------------------
# READ AND PROCESS VEHICLE CSV
# --------------------------------------------------

def process_vehicles(csv_path, vehicle_id=None):
    """
    Read and preprocess the vehicle CSV file.

    vehicle_id:
        None -> process all vehicles
        String -> process only selected vehicle

    Returns:
        Dictionary with cleaned records and report.
    """

    path = Path(csv_path)

    if not path.is_file():
        raise FileNotFoundError(
            f"Vehicle CSV not found: {csv_path}"
        )

    records = []

    # ----------------------------------------------
    # STEP 1: READ CSV
    # ----------------------------------------------

    with path.open(
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        reader = csv.DictReader(file)

        if not reader.fieldnames:
            raise ValueError(
                "CSV is empty or has no header row"
            )

        headers = [
            header.strip()
            for header in reader.fieldnames
        ]

        if "vehicle_id" not in headers:
            raise ValueError(
                "Required CSV column 'vehicle_id' is missing"
            )

        for row_number, row in enumerate(
            reader,
            start=2
        ):
            cleaned_row = {}

            for key, value in row.items():
                if key is not None:
                    cleaned_row[key.strip()] = (
                        value if value is not None else ""
                    )

            normalized = normalize_vehicle(cleaned_row)

            # Optional vehicle filter
            if vehicle_id is not None:
                if normalized.get("vehicle_id") != vehicle_id:
                    continue

            records.append({
                "row_number": row_number,
                "data": normalized
            })

    # ----------------------------------------------
    # STEP 2: INITIALIZE TRACKING
    # ----------------------------------------------

    exact_seen = set()

    id_configurations = {}

    duplicates = []
    conflicts = []
    invalid = []
    candidates = []

    # ----------------------------------------------
    # STEP 3: VALIDATE AND DETECT DUPLICATES
    # ----------------------------------------------

    for item in records:

        row_number = item["row_number"]
        data = item["data"]

        fingerprint = tuple(
            sorted(data.items())
        )

        # Exact duplicate detection
        if fingerprint in exact_seen:

            duplicates.append({
                "row_number": row_number,
                "status": "duplicate",
                "message": (
                    "Exact duplicate of an earlier normalized row"
                ),
                "record": data
            })

            continue

        exact_seen.add(fingerprint)

        vehicle_id_value = data.get(
            "vehicle_id", ""
        ).strip()

        # ------------------------------------------
        # Detect conflicting vehicle configuration
        # ------------------------------------------

        if vehicle_id_value:

            previous = id_configurations.get(
                vehicle_id_value
            )

            if (
                previous is not None
                and previous != fingerprint
            ):

                conflicts.append({
                    "row_number": row_number,
                    "status": "conflict",
                    "message": (
                        f"Vehicle ID {vehicle_id_value!r} "
                        "has conflicting data"
                    ),
                    "record": data
                })

                # Mark earlier candidate as conflicting
                for candidate in candidates:

                    if (
                        candidate["data"].get(
                            "vehicle_id", ""
                        ).strip() == vehicle_id_value
                    ):
                        candidate["conflict"] = True

                continue

            id_configurations[
                vehicle_id_value
            ] = fingerprint

        # Validate record
        issues = validate_vehicle(
            data,
            row_number
        )

        candidates.append({
            "row_number": row_number,
            "data": data,
            "issues": issues,
            "conflict": False
        })

    # ----------------------------------------------
    # STEP 4: SEPARATE VALID AND INVALID RECORDS
    # ----------------------------------------------

    valid = []
    valid_source_rows = []

    for item in candidates:

        if item["conflict"]:

            conflicts.append({
                "row_number": item["row_number"],
                "status": "conflict",
                "message": (
                    "Vehicle ID has conflicting "
                    "configurations and was excluded"
                ),
                "record": item["data"]
            })

        elif item["issues"]:

            invalid.append({
                "row_number": item["row_number"],
                "status": "invalid",
                "message": "; ".join(item["issues"]),
                "record": item["data"]
            })

        else:

            valid.append(item["data"])
            valid_source_rows.append(item["row_number"])

    # ----------------------------------------------
    # STEP 5: GENERATE VEHICLE STATISTICS
    # ----------------------------------------------

    type_counts = Counter()
    axle_counts = Counter()

    for record in valid:

        vehicle_type = next(
            (
                value
                for key, value in record.items()
                if key.lower() in (
                    "vehicle_type",
                    "vehicle_class",
                    "type",
                    "class"
                ) and value
            ),
            "not supplied"
        )

        axle_configuration = next(
            (
                value
                for key, value in record.items()
                if key.lower() in (
                    "axle_configuration",
                    "axle_config",
                    "axle_count",
                    "number_of_axles"
                ) and value
            ),
            "not supplied"
        )

        type_counts[vehicle_type] += 1

        axle_counts[axle_configuration] += 1

    # ----------------------------------------------
    # STEP 6: BUILD COMPLETE REPORT
    # ----------------------------------------------

    report = {
        "valid_vehicles": valid,
        "valid_source_rows": valid_source_rows,
        "invalid_vehicles": invalid,
        "duplicate_vehicles": duplicates,
        "conflicts": conflicts,

        "stats": {
            "total_input_rows": len(records),

            "unique_valid_vehicles": len(valid),

            "exact_duplicate_rows": len(duplicates),

            "conflicting_vehicle_records": len(conflicts),

            "invalid_records": len(invalid),

            "vehicles_by_type": dict(type_counts),

            "vehicles_by_axle_configuration": dict(
                axle_counts
            )
        }
    }

    return report


# --------------------------------------------------
# COMPACT MONGODB REPORT
# --------------------------------------------------

def build_import_report(result):
    """
    Build a compact report for MongoDB.

    Keep only up to 100 issue examples per category.
    Full statistics are retained.
    """

    sample_limit = 100

    invalid = result["invalid_vehicles"]
    duplicates = result["duplicate_vehicles"]
    conflicts = result["conflicts"]

    return {
        "stats": result["stats"],

        "issues": {
            "invalid": invalid[:sample_limit],

            "duplicates": duplicates[:sample_limit],

            "conflicts": conflicts[:sample_limit]
        },

        "issue_samples_truncated": {
            "invalid": len(invalid) > sample_limit,

            "duplicates": len(duplicates) > sample_limit,

            "conflicts": len(conflicts) > sample_limit
        }
    }


# --------------------------------------------------
# MAIN FUNCTION
# --------------------------------------------------

def main():

    parser = argparse.ArgumentParser(
        description="TollTally Vehicle CSV Processor"
    )

    parser.add_argument(
        "file_path",
        help="Path to vehicles.csv"
    )

    parser.add_argument(
        "--jsonl",
        action="store_true",
        help="Output records and report as JSONL for Rust"
    )

    parser.add_argument(
        "--vehicle-id",
        default=None,
        help="Filter for a specific vehicle ID"
    )

    args = parser.parse_args()

    try:

        # Process CSV
        result = process_vehicles(
            args.file_path,
            vehicle_id=args.vehicle_id
        )

        # ------------------------------------------
        # JSONL MODE: RUST INTEGRATION
        # ------------------------------------------

        if args.jsonl:
            for key, status in (
                ("invalid_vehicles", "rejected"),
                ("duplicate_vehicles", "ignored"),
                ("conflicts", "rejected"),
            ):
                for issue in result[key]:
                    record = issue.get("record") or {}
                    print(json.dumps({"type": "issue", "data": {
                        "row": issue.get("row_number"),
                        "vehicle_id": issue.get("vehicle_id") or record.get("vehicle_id"),
                        "status": status,
                        "reason": issue.get("message") or issue.get("reason") or key.replace("_", " "),
                    }}))

            for vehicle, row in zip(result["valid_vehicles"], result["valid_source_rows"]):
                emit_record({**vehicle, "source_row": row})

            compact_report = build_import_report(
                result
            )

            emit_report(compact_report)

        # ------------------------------------------
        # NORMAL MODE: STANDALONE PROCESSOR
        # ------------------------------------------

        else:

            print(
                json.dumps(
                    result,
                    indent=2,
                    allow_nan=False
                )
            )

    except Exception as error:

        print(
            f"Vehicle processor error: {error}",
            file=sys.stderr
        )

        sys.exit(1)


# --------------------------------------------------
# ENTRY POINT
# --------------------------------------------------

if __name__ == "__main__":
    main()
