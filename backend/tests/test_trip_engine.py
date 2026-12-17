import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROCESSORS = Path(__file__).resolve().parents[1] / "processors"
sys.path.insert(0, str(PROCESSORS))

from trip_engine import Point, detect_stops, split_vehicle, vehicle_class


class TripEngineTests(unittest.TestCase):
    def test_pricing_type_and_segmentation_class_are_independent(self):
        three, config3 = vehicle_class({"vehicle_type": "3AxlesTruck"})
        five, config5 = vehicle_class({"vehicle_type": "5AxlesTruck"})
        self.assertEqual((three, config3[:4]), (five, config5[:4]))
        self.assertEqual((config3[-1], config5[-1]), ("3AxlesTruck", "5AxlesTruck"))
        self.assertEqual(vehicle_class({"type": "truck", "axles": 5})[1][-1], "5AxlesTruck")

    def test_continuous_gps_retains_midnight_and_vehicle_class(self):
        start = datetime(2026, 12, 1, 22, tzinfo=timezone.utc)
        rows = [{"vehicle_id": "5", "latitude": 40 + i * .003, "longitude": -74,
                 "timestamp": (start + timedelta(minutes=i * 2)).isoformat()} for i in range(181)]
        payload = {"vehicle_id": "5", "vehicle_config": {"vehicle_type": "5AxlesTruck"}, "points": rows}
        bridge = subprocess.run([sys.executable, "-B", str(PROCESSORS / "trip_bridge.py")],
                                input=json.dumps(payload), text=True, capture_output=True, check=True)
        result = json.loads(bridge.stdout)
        self.assertEqual(result["trip_count"], 1)
        trip, = result["trips"]
        self.assertEqual(trip["start"], "2026-12-01T22:00:00Z")
        self.assertEqual(trip["end"], "2026-12-02T04:00:00Z")
        self.assertEqual(trip["tollguru_type"], "5AxlesTruck")

    def test_silence_and_discontinuity_are_distinguished(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        points = [Point("v", lat, -74, start + timedelta(minutes=minute))
                  for lat, minute in [(40.0, 0), (40.02, 30), (40.02, 35), (42.0, 40)]]
        stops, warnings = detect_stops(points, 60)
        self.assertEqual([warning["confidence"] for warning in warnings],
                         ["ambiguous_gps_silence", "likely_stop", "discontinuous_gps_trace"])
        self.assertTrue(any(stop.kind == "discontinuity" for stop in stops))

    def test_short_ticket_recovery_requires_explicit_evidence_and_movement(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        end = start + timedelta(minutes=1)
        points = [Point("v", 40, -74, start), Point("v", 40.002, -74, end)]
        config = {"vehicle_type": "5AxlesTruck"}
        baseline = split_vehicle(points, "v", config, [(start, end)])
        self.assertEqual(baseline["skipped"][0]["reason"], "too_few_points")
        self.assertTrue(baseline["skipped"][0]["context"]["verified_ticket_intervals"])
        self.assertFalse(split_vehicle(points, "v", config, [], recover_verified_ticket_segments=True)["trips"])
        recovered = split_vehicle(points, "v", config, [(start, end)], recover_verified_ticket_segments=True)
        self.assertEqual(recovered["trips"][0]["recovered_from"], "too_few_points")
        jitter = [points[0], Point("v", 40.0001, -74, end)]
        self.assertFalse(split_vehicle(jitter, "v", config, [(start, end)],
                                       recover_verified_ticket_segments=True)["trips"])
