import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

PROCESSORS = Path(__file__).resolve().parents[1] / "processors"
sys.path.insert(0, str(PROCESSORS))

from trip_engine import Point, TollGuruRun, clean_points, detect_stops, km, point_csv, split_vehicle, vehicle_class


class TripEngineTests(unittest.TestCase):
    def test_pricing_type_and_segmentation_class_are_independent(self):
        three, config3 = vehicle_class({"vehicle_type": "3AxlesTruck"})
        five, config5 = vehicle_class({"vehicle_type": "5AxlesTruck"})
        self.assertEqual((three, config3[0]), (five, config5[0]))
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

    def test_bridge_keeps_trips_with_no_safe_24_hour_cut(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        rows = [{"vehicle_id": "v", "latitude": 40 + i * .02 + (0.01 if i >= 300 else 0),
                 "longitude": -74, "timestamp": (
                     start + timedelta(minutes=i * 2 + (1 if i >= 300 else 0))
                 ).isoformat()} for i in range(751)]
        payload = {"vehicle_id": "v", "vehicle_config": {"vehicle_type": "5AxlesTruck"}, "points": rows}
        bridge = subprocess.run([sys.executable, "-B", str(PROCESSORS / "trip_bridge.py")],
                                input=json.dumps(payload), text=True, capture_output=True, check=True)
        result = json.loads(bridge.stdout)
        self.assertEqual(result["trip_count"], 1)
        trip, = result["trips"]
        self.assertEqual(trip["gps_quality"]["gap_count"], 1)
        self.assertTrue(any(warning["type"] == "no_safe_stop_within_24_hours"
                            for warning in result["warnings"]))

    def test_fixed_dwell_accepts_seventy_five_meters_for_fifteen_minutes(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for dwell in (14, 15):
            with self.subTest(dwell=dwell):
                pings = [(0, 40), (2, 40.007), (4, 40.014),
                         (7, 40.0146), (10, 40.0146), (13, 40.0146), (16, 40.0146),
                         (4 + dwell, 40.0146), (5 + dwell, 40.020),
                         (6 + dwell, 40.027), (7 + dwell, 40.034)]
                points = [Point("v", lat, -74, start + timedelta(minutes=minute)) for minute, lat in pings]
                result = split_vehicle(points, "v", {"vehicle_type": "5AxlesTruck"}, [])
                self.assertEqual(result["threshold_minutes"], 15)
                self.assertEqual(len(result["trips"]), 1 if dwell == 14 else 2)
                self.assertEqual(sum(len(trip["points"]) for trip in result["trips"]), len(points))

    def test_silence_and_discontinuity_are_distinguished(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        points = [Point("v", lat, -74, start + timedelta(minutes=minute))
                  for lat, minute in [(40.0, 0), (40.02, 30), (40.02, 35), (42.0, 40)]]
        stops, warnings = detect_stops(points, 60)
        self.assertEqual([warning["confidence"] for warning in warnings],
                         ["ambiguous_gps_silence", "likely_stop", "discontinuous_gps_trace"])
        self.assertTrue(any(stop.kind == "discontinuity" for stop in stops))

    def test_short_moving_trip_is_kept_and_jitter_is_in_manifest(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        end = start + timedelta(minutes=1)
        points = [Point("v", 40, -74, start), Point("v", 40.002, -74, end)]
        config = {"vehicle_type": "5AxlesTruck"}
        result = split_vehicle(points, "v", config, [])
        self.assertEqual(result["trips"][0]["points"], points)
        self.assertEqual(result["recovered_fragments"][0]["decision"], "kept_short_trip")
        jitter = [points[0], Point("v", 40.0001, -74, end)]
        result = split_vehicle(jitter, "v", config, [])
        self.assertFalse(result["trips"])
        self.assertEqual(result["unpriceable_fragments"][0]["status"], "unpriceable")

    def test_offset_sorting_deduplicates_only_an_identical_observation(self):
        rows = [
            {"lat": 40.02, "lon": -74, "timestamp": "2026-12-01T10:20:00-07:00"},
            {"lat": 40, "lon": -74, "timestamp": "2026-12-01T11:00:00-06:00"},
            {"lat": 40, "lon": -74, "timestamp": "2026-12-01T17:00:00Z"},
            {"lat": 40.001, "lon": -74, "timestamp": "2026-12-01T17:00:00Z"},
        ]
        points, stats = clean_points(rows, "v")
        self.assertEqual([p.latitude for p in points], [40, 40.001, 40.02])
        self.assertEqual(stats["exact_duplicates"], 1)
        self.assertEqual(stats["out_of_order_sorted"], 1)
        self.assertEqual(stats["same_time_conflicts"], 1)

    def test_submicrosecond_observations_preserve_distinct_trip_input(self):
        rows = [
            {"lat": 40, "lon": -74, "timestamp": "2026-12-01T00:00:00.000000002Z"},
            {"lat": 40, "lon": -74, "timestamp": "2026-11-30T18:00:00.000000001-06:00"},
        ]
        points, stats = clean_points(rows, "v")
        self.assertEqual(stats.get("exact_duplicates", 0), 0)
        self.assertEqual(len(points), 2)
        self.assertLess(point_csv(points).index(".000000001Z"), point_csv(points).index(".000000002Z"))

    def test_cleaning_removes_isolated_spikes_and_boomerangs(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        rows = [
            {"lat": lat, "lon": -74, "timestamp": start + timedelta(minutes=minute)}
            for minute, lat in [(0, 40), (1, 40.15), (2, 40), (32, 40.15), (33, 40), (34, 40.003)]
        ]
        points, stats = clean_points(rows, "v")
        self.assertEqual([p.latitude for p in points], [40, 40, 40, 40.003])
        self.assertEqual((stats["isolated_spikes"], stats["boomerangs"]), (1, 1))

    def test_haversine_measures_east_west_at_the_equator(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        a, b = Point("v", 0, 0, now), Point("v", 0, 1, now)
        self.assertAlmostEqual(km(a, b), 111.195, places=3)
        self.assertEqual(km(a, b), km(b, a))

    def test_boomerang_near_duplicate_turnaround(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        rows = [{"lat": lat, "lon": -74, "timestamp": start + timedelta(minutes=minute)}
                for minute, lat in [(0, 40), (30, 40.15), (30, 40.15),
                                    (31, 40.1505), (32, 40.0005), (33, 40.003)]]
        points, stats = clean_points(rows, "v")
        self.assertEqual([point.latitude for point in points], [40, 40.0005, 40.003])
        self.assertEqual(stats["exact_duplicates"], 1)
        self.assertEqual(stats["boomerangs"], 1)

    def test_routing_recovery_obeys_budget_and_reuses_segment_cache(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        points = [Point("v", 40 + i * .001, -74, start + timedelta(minutes=i)) for i in range(20)]
        failure = {"http_status": 400, "ok": False, "response": {"message": "Routing failed"}}
        def routed(toll_id):
            return {"http_status": 200, "ok": True,
                    "response": {"route": {"tolls": [{"id": toll_id}], "costs": {"minimumTollCost": 3}}}}

        args = SimpleNamespace(api_url="https://example.invalid", api_key="test", send=True, max_calls=2)
        with TemporaryDirectory() as temp:
            with patch("trip_engine.send_tollguru", side_effect=[failure, routed("left")]) as send:
                result, calls = TollGuruRun(args, Path(temp), {}).price_trip(points, "5AxlesTruck", "v")
                self.assertEqual((calls, send.call_count), (2, 2))
                self.assertEqual([part["status"] for part in result["segments"]], ["routed", "unresolved"])
                self.assertEqual(result["segments"][1]["reason"], "call_budget_exhausted")
            with patch("trip_engine.send_tollguru", return_value=routed("right")) as send:
                result, calls = TollGuruRun(args, Path(temp), {}).price_trip(points, "5AxlesTruck", "v")
                self.assertEqual((calls, send.call_count), (1, 1))
                self.assertEqual(result["recovery"], "recovered")
                self.assertEqual(result["tolls"], [{"id": "left"}, {"id": "right"}])
                self.assertEqual(result["segments"][0]["end_index"], result["segments"][1]["start_index"])
                self.assertEqual([(part["start_index"], part["end_index"]) for part in result["routed_ranges"]],
                                 [(0, len(points) - 1)])
            args.send = False
            with patch("trip_engine.send_tollguru") as send:
                cached, calls = TollGuruRun(args, Path(temp), {}).price_trip(points, "5AxlesTruck", "v")
                send.assert_not_called()
                self.assertEqual((cached, calls), (result, 0))

    def test_only_small_routing_failures_are_dropped(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        points = [Point("v", 40 + i * .001, -74, start + timedelta(minutes=i)) for i in range(20)]
        failure = {"http_status": 500, "ok": False, "response": {"code": "ROUTING_ERROR"}}
        args = SimpleNamespace(api_url="https://example.invalid", api_key="test", send=True, max_calls=10)
        with TemporaryDirectory() as temp, patch("trip_engine.send_tollguru", return_value=failure):
            pricing = TollGuruRun(args, Path(temp), {})
            result, calls = pricing.price_trip(points, "5AxlesTruck", "v", max_depth=0)
            self.assertEqual((calls, result["segments"][0]["status"]), (1, "unresolved"))
            result, calls = pricing.price_trip(points[:8], "5AxlesTruck", "small")
            self.assertEqual((calls, result["segments"][0]["status"]), (1, "dropped"))
            self.assertEqual(result["tolls"], [])

    def test_fragments_join_neighbours_and_bridge_keeps_the_left_id(self):
        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        points = [Point("v", lat, -74, base + timedelta(minutes=minute)) for minute, lat in
                  [(0, 40), (2, 40.001), (22, 40.001), (24, 40.008), (26, 40.015),
                   (46, 40.015), (48, 40.022), (50, 40.029)]]
        config = {"vehicle_type": "car"}
        initial = split_vehicle(points, "v", config, [])
        self.assertEqual(len(initial["trips"]), 2)
        self.assertEqual(initial["recovered_fragments"][0]["decision"], "fragment_merged_next")
        merged = split_vehicle(points, "v", config, [], bridge_guard=lambda a, b: ("ticket_bridge_merged", 1, []))
        trip, = merged["trips"]
        self.assertEqual(trip["trip_id"], initial["trips"][0]["trip_id"])
        self.assertEqual(trip["points"], points)
        self.assertEqual(merged["bridge_calls"], 1)
        self.assertTrue(merged["merged_boundaries"][0]["protected"])

    def test_long_stop_bridges_only_with_verified_crossing(self):
        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        points = [Point("v", lat, -74, base + timedelta(minutes=minute)) for minute, lat in
                  [(0, 40), (2, 40.007), (4, 40.014),
                   (64, 40.015), (66, 40.022), (68, 40.029)]]
        config = {"vehicle_type": "car"}
        initial = split_vehicle(points, "v", config, [])
        left, right = initial["trips"]
        self.assertEqual(initial["boundary_decisions"][0]["decision"], "awaiting_pricing")

        ticket = {"type": "ticket",
                  "start": {"id": "entry", "timestamp": points[1].timestamp.isoformat()},
                  "end": {"id": "exit", "timestamp": points[4].timestamp.isoformat()}}
        def routed(events):
            return {"http_status": 200, "ok": True, "response": {"route": {"tolls": events}}}

        args = SimpleNamespace(api_url="https://example.invalid", api_key="test", send=True, max_calls=3)
        with TemporaryDirectory() as temp:
            pricing = TollGuruRun(args, Path(temp), {})
            # The constituent responses contain ordinary tolls but omit the crossing.
            reply = routed([{"id": "barrier"}])
            with patch("trip_engine.send_tollguru", return_value=reply):
                for trip in (left, right):
                    pricing.price(point_csv(trip["points"]), trip["tollguru_type"], trip["trip_id"])
            with patch("trip_engine.send_tollguru", return_value=routed([ticket, ticket])) as send:
                result = split_vehicle(points, "v", config, [], bridge_guard=pricing.boundary)
                send.assert_called_once()
            merged, = result["trips"]
            self.assertEqual(merged["trip_id"], left["trip_id"])
            self.assertEqual(merged["points"], points)
            boundary, = result["merged_boundaries"]
            self.assertEqual(boundary["tickets"], [{"entry": left["points"][1].timestamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                    "exit": right["points"][1].timestamp.strftime("%Y-%m-%dT%H:%M:%SZ")}])
            self.assertEqual(result["bridge_calls"], 1)
            self.assertEqual(pricing.boundary(left, right)[1], 0)

        with TemporaryDirectory() as temp:
            pricing = TollGuruRun(args, Path(temp), {})
            with patch("trip_engine.send_tollguru", return_value=routed([{"type": "ticket", "start": ticket["start"]}])):
                result = split_vehicle(points, "v", config, [], bridge_guard=pricing.boundary)
            self.assertEqual(len(result["trips"]), 2)
            self.assertEqual(result["boundary_decisions"][0]["decision"], "no_crossing_ticket")

        for minutes, latitude_offset, reason in (
            (0, .05, "bridge_resume_too_far"),
            (24 * 60, 0, "bridge_gap_over_24_hours"),
        ):
            with self.subTest(reason=reason), patch("trip_engine.TollGuruRun.boundary") as guard:
                shifted = points[:3] + [
                    Point(point.vehicle_id, point.latitude + latitude_offset, point.longitude,
                          point.timestamp + timedelta(minutes=minutes)) for point in points[3:]
                ]
                result = split_vehicle(shifted, "v", config, [], bridge_guard=guard)
                guard.assert_not_called()
                self.assertEqual(len(result["trips"]), 2)
                self.assertEqual(result["boundary_decisions"][0]["decision"], reason)

    def test_24_hour_cut_can_use_a_stop_shorter_than_fifteen_minutes(self):
        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        times = [15 * index - (4 if index >= 85 else 0) for index in range(110)]
        points = [Point("v", 40 + (index - (index >= 85)) * .08, -74,
                        base + timedelta(minutes=minute)) for index, minute in enumerate(times)]
        result = split_vehicle(points, "v", {"vehicle_type": "5AxlesTruck"}, [])
        self.assertEqual(len(result["trips"]), 2)
        self.assertTrue(any(row["decision"] == "length_split" for row in result["boundary_decisions"]))
        self.assertEqual(sum(len(trip["points"]) for trip in result["trips"]), len(points))
