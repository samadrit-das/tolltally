"""Download canonical completed CSV exports from a running TollTally backend."""
import argparse
import csv
from io import StringIO
from pathlib import Path
from shutil import copyfile
from urllib.request import urlopen


EXPORTS = {"trips": "trips.csv", "tolls": "tolls.csv", "daily-summary": "daily_summary.csv"}


def export(base_url, directory):
    datasets = {}
    for endpoint, filename in EXPORTS.items():
        with urlopen(f"{base_url.rstrip('/')}/api/exports/{endpoint}", timeout=90) as response:
            if response.headers.get_content_type() != "text/csv":
                raise ValueError(f"{endpoint} did not return CSV")
            datasets[filename] = response.read()
    directory.mkdir(parents=True, exist_ok=True)
    summary = directory / "daily_summary.csv"
    experimental = directory / "day3_summary.csv"
    if summary.is_file() and not experimental.exists():
        with summary.open(encoding="utf-8-sig", newline="") as existing:
            columns = next(csv.reader(existing), [])
        if "mode" in columns:
            copyfile(summary, experimental)
    for filename, data in datasets.items():
        destination = directory / filename
        temporary = destination.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(destination)
        count = sum(1 for _ in csv.DictReader(StringIO(data.decode("utf-8"))))
        print(f"{destination} ({count} rows)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "results")
    options = parser.parse_args()
    export(options.base_url, options.output)
