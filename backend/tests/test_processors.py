from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "processors"))

import day3_engine
from gps_processor import process_gps
from trip_engine import vehicle_class
from vehicles_processor import process_vehicles


class ProcessorTests(unittest.TestCase):
    def test_long_vehicle_id_dedup_and_axle_normalization(self):
        vehicle = "00012345678901234567890"
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "vehicles.csv"
            path.write_text(f"vehicle_id,vehicle_type\n{vehicle},5AxlesTruck\n{vehicle},5AxlesTruck\n")
            report = process_vehicles(path)
        self.assertEqual(report["valid_vehicles"][0]["vehicle_id"], vehicle)
        self.assertEqual(report["valid_vehicles"][0]["axle_count"], 5)
        self.assertEqual(report["stats"]["exact_duplicate_rows"], 1)
        self.assertEqual(vehicle_class(report["valid_vehicles"][0])[1][-1], "5AxlesTruck")

    def test_parquet_normalization_and_coordinate_rejection(self):
        rows = [
            {"vehicle_id": "0001", "latitude": 41.6, "longitude": -87.7, "timestamp": "2026-12-02T10:00:00+05:30"},
            {"vehicle_id": "0001", "latitude": 92.0, "longitude": -87.7, "timestamp": "2026-12-02T10:01:00+05:30"},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "gps.parquet"
            pq.write_table(pa.Table.from_pylist([*rows, rows[0]]), path)
            report = process_gps(path)
        self.assertEqual(report["stats"]["invalid_gps_records"], 1)
        self.assertEqual(report["stats"]["exact_duplicates"], 1)
        self.assertIn("04:30:00", str(report["valid_points"][0]["timestamp"]))

    def test_gps_jsonl_streams_sorted_points_and_keeps_full_issue_counts(self):
        later = {"vehicle_id": "0001", "latitude": 41.6, "longitude": -87.7, "timestamp": "2026-12-02T10:15:00Z"}
        earlier = {**later, "timestamp": "2026-12-02T10:00:00Z"}
        tied = {**earlier, "latitude": 41.5}
        zero = {**earlier, "latitude": 0.0}
        rows = [later, earlier, tied, zero, zero, *([earlier] * 102)]
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(StringIO()) as output:
            path = Path(temporary) / "gps.parquet"
            pq.write_table(pa.Table.from_pylist(rows), path, row_group_size=2)
            process_gps(path, jsonl=True)
            messages = [json.loads(line) for line in output.getvalue().splitlines()]

        self.assertEqual([item["data"]["source_row"] for item in messages if item["type"] == "record"], [2, 3, 1])
        self.assertEqual(sum(item["type"] == "issue" for item in messages), 105)
        report = messages[-1]["data"]
        self.assertEqual(report["stats"]["exact_duplicates"], 103)
        self.assertEqual(report["stats"]["invalid_gps_records"], 1)
        self.assertEqual(report["stats"]["out_of_order_records"], 1)
        self.assertEqual(report["warning_count"], 1)
        self.assertEqual(len(report["issues"]["duplicates"]), 100)
        self.assertTrue(report["issue_samples_truncated"]["duplicates"])

    def test_ticket_pairs_preserve_occurrences_and_unknown_entry(self):
        ticket = {"type": "ticketSystem2", "start": {"road": "A", "arrival": {"time": "2026-12-02T10:00:00Z"}},
                  "end": {"road": "A", "arrival": {"time": "2026-12-02T12:00:00Z"}}}
        second = {**ticket, "start": {"road": "A", "arrival": {"time": "2026-12-02T14:00:00Z"}},
                  "end": {"road": "A", "arrival": {"time": "2026-12-02T16:00:00Z"}}}
        intervals, unresolved = day3_engine.ticket_intervals(
            {"route": {"tolls": [ticket, second, {"type": "ticketSystem2", "end": ticket["end"]},
                                 {"type": "barrier", "end": ticket["end"]}]}}
        )
        self.assertEqual(len(intervals), 2)
        self.assertEqual(len(unresolved), 1)
        self.assertIsNone(unresolved[0]["entry"])

    def test_day3_does_not_replace_failed_trip_totals(self):
        start = datetime(2026, 12, 2, 10, tzinfo=timezone.utc)
        records = [{"vehicle_id": "01", "latitude": 41.66 + i * 0.0015, "longitude": -87.75,
                    "timestamp": (start + timedelta(minutes=i)).isoformat()} for i in range(14)]

        def sender(_csv, vehicle_type, label):
            self.assertEqual(vehicle_type, "5AxlesTruck")
            if "_day2_" in label:
                raise ValueError("mock routing error")
            return {"summary": {"currency": "USD"}, "route": {"hasTolls": False, "tolls": []}}

        result = day3_engine.analyze(
            {"vehicle_id": "01", "vehicle_config": {"vehicle_type": "5AxlesTruck"}, "points": records}, sender
        )
        self.assertEqual(result["modes"]["day2"]["summary"]["failed_segments"], 1)
        self.assertIsNone(result["modes"]["day2"]["summary"]["toll_cost"])
        self.assertEqual(result["modes"]["whole_day"]["summary"]["toll_cost"], 0)
        self.assertEqual(result["modes"]["thirty_min"]["summary"]["toll_cost"], 0)


if __name__ == "__main__":
    unittest.main()
