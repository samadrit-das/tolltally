import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reconciliation.repricing import match_repriced_passages
from reconciliation.status_classifier import price_outcome, reconcile
from reconciliation.vehicle_rates import axle_vote, class_decisions, consensus
from trip_processing.trip_adapter import engine_module


class FinalClassificationTests(unittest.TestCase):
    stamp = datetime(2025, 10, 10, 15, tzinfo=timezone.utc)

    def invoice(self, index=0, **fields):
        return {"record_id": str(index), "source_index": index, "transaction_id": str(index), "tag_no": "0004",
                "unit": "1027", "amount": Decimal("4"), "agency": "TEST", "entry_plaza": "Gate",
                "toll_timestamp": self.stamp, **fields}

    def trip(self, trip_id="T", **fields):
        return {"trip_id": trip_id, "vehicle_id": "1027", "tollguru_type": "5AxlesTruck",
                "vehicle_type_source": "default", "start": self.stamp-timedelta(hours=4),
                "end": self.stamp+timedelta(hours=4), **fields}

    def event(self, event_id="E", **fields):
        return {"event_id": event_id, "trip_id": "T", "unit_id": "1027", "timestamp": self.stamp,
                "plaza_id": "10", "plaza_name": "Gate", "agency": "TEST",
                "raw": {"tagCost": "4", "lat": 30, "lng": -97}, **fields}

    def test_final_precedence_and_missing_fields(self):
        rows, _ = reconcile([
            self.invoice(0, unit=None, amount=Decimal("-4")),
            self.invoice(1, unit=None), self.invoice(2, toll_timestamp=None),
            self.invoice(3, unit="2894"),
            self.invoice(4, amount=None),
        ], [self.event()], [self.trip()], [], "run")
        self.assertEqual([row["match_type"] for row in rows],
                         ["refund", "unassigned", "unmatched", "no-gps", "unmatched"])
        self.assertEqual(rows[2]["reason_code"], "invoice_time_missing")
        self.assertEqual(rows[4]["reason_code"], "invalid_billed_amount")
        self.assertFalse(rows[2]["disputable"])
        self.assertFalse(rows[4]["disputable"])

    def test_verified_mapping_needs_agreement_and_direction_independent_of_amount(self):
        for count, reversed_heading, verified in ((2, False, False), (3, True, False), (3, False, True)):
            with self.subTest(count=count, reversed_heading=reversed_heading):
                invoices, events, gps = [], [], []
                for i in range(count):
                    stamp = self.stamp+timedelta(minutes=10*i)
                    name = "X42NB"
                    invoices.append(self.invoice(i, entry_plaza=name, toll_timestamp=stamp, amount=Decimal("19")))
                    events.append(self.event(str(i), timestamp=stamp))
                    offset = -.001 if reversed_heading else .001
                    gps.extend([{"timestamp": stamp-timedelta(seconds=30), "latitude": 30-offset, "longitude": -97},
                                {"timestamp": stamp+timedelta(seconds=30), "latitude": 30+offset, "longitude": -97}])
                artifacts = {}
                rows, _ = reconcile(invoices, events, [self.trip()], [], "run", gps_points={"1027": gps}, artifacts=artifacts)
                self.assertEqual(artifacts["plaza_maps"][0]["verified"], verified)
                self.assertTrue(all(bool(row["matched_toll_event_id"]) == verified for row in rows))
                self.assertTrue(all(row["plaza_map_unverified"] != verified for row in rows))

    def test_mapping_ninety_percent_boundary(self):
        for winners in (8, 9):
            with self.subTest(winners=winners):
                invoices, events = [], []
                for i in range(10):
                    stamp = self.stamp+timedelta(minutes=10*i)
                    invoices.append(self.invoice(i, entry_plaza="X42", toll_timestamp=stamp))
                    events.append(self.event(str(i), timestamp=stamp, plaza_id="10" if i < winners else "11"))
                artifacts = {}
                reconcile(invoices, events, [self.trip()], [], "run", artifacts=artifacts)
                self.assertEqual(artifacts["plaza_maps"][0]["verified"], winners == 9)

    def test_reviewed_bluebonnet_bearing_does_not_override_invoice_direction_conflict(self):
        latitude, longitude = 29.814557, -97.761253
        invoice = self.invoice(agency="HCTRA", entry_plaza="13C-BLUNB", entry_location_name="13C-BLUSB-01")
        event = self.event(agency="TXTAG", plaza_id="112300800", raw={"id": 112300800, "lat": latitude, "lng": longitude})
        gps = [{"timestamp": self.stamp+timedelta(seconds=offset), "latitude": latitude+delta,
                "longitude": longitude+delta*1.32} for offset, delta in ((-30, -.001), (30, .001))]
        artifacts = {}
        rows, _ = reconcile([invoice], [event], [self.trip()], [], "run",
                            artifacts=artifacts, gps_points={"1027": gps})
        proposal, = artifacts["plaza_maps"]
        self.assertTrue(proposal["verified"])
        self.assertEqual(proposal["provider_exit_id"], "112300800")
        check, = proposal["reviewed_direction_checks"]
        self.assertEqual((check["signed_direction"], check["compass_quadrant"], check["consistent"]), ("NB", "EB", True))
        self.assertEqual((rows[0]["reason_code"], rows[0]["subtype"]), ("plaza_direction_conflict", "unverified"))

    def test_fleet_rate_order_and_unverified_default_difference(self):
        rates = {"2AxlesTruck": (Decimal("2"), None), "3AxlesTruck": (Decimal("4"), Decimal("5")),
                 "5AxlesTruck": (Decimal("7"), None)}
        fleet = {"tag_rate": Decimal("4"), "plate_rate": Decimal("5"), "class_used": "3AxlesTruck",
                 "class_source": "fleet", "rates_by_class": rates}
        default = dict(fleet, class_used="5AxlesTruck", class_source="default", tag_rate=Decimal("7"), plate_rate=None)
        cases = [(fleet, "4", True, "gps-rate", None), (fleet, "4", False, "rate", None),
                 (fleet, "5", True, "plate-overcharge", None), (fleet, "7", True, "misclassification", None),
                 (default, "5", True, "unmatched", "unverified"),
                 (fleet, "6", False, "unmatched", "overcharge"), (fleet, "3", False, "unmatched", "undercharge")]
        for decision, amount, gps, kind, subtype in cases:
            with self.subTest(amount=amount, source=decision["class_source"]):
                result = price_outcome(Decimal(amount), decision, gps)
                self.assertEqual((result[1], result[4]), (kind, subtype))
        self.assertIsNone(engine_module().fleet_axle_class({"vehicle_class": "truck3plus"}))
        self.assertEqual(engine_module().fleet_axle_class({"axle_count": 2}), "2AxlesTruck")

    def test_axle_votes_exclude_self_and_prefer_trip_over_unit(self):
        rates = {"2AxlesTruck": (Decimal("2"), None), "3AxlesTruck": (Decimal("4"), Decimal("5")),
                 "5AxlesTruck": (Decimal("7"), None)}
        self.assertEqual(axle_vote(Decimal("4.01"), rates), "3AxlesTruck")
        self.assertIsNone(axle_vote(Decimal("4.01"), dict(rates, **{"2AxlesTruck": (Decimal("4.02"), None)})))
        self.assertIsNone(axle_vote(Decimal("4"), {"3AxlesTruck": rates["3AxlesTruck"]}))
        from collections import Counter
        self.assertEqual(consensus(Counter({"3AxlesTruck": 4, "5AxlesTruck": 1}), 5), "3AxlesTruck")
        self.assertIsNone(consensus(Counter({"3AxlesTruck": 3, "5AxlesTruck": 2}), 5))
        invoices = [self.invoice(i, amount=Decimal("4")) for i in range(5)]
        links = {i: (self.event(str(i)), self.trip(), 0, 1) for i in range(5)}
        names = {str(i): rates for i in links}
        two = {i: links[i] for i in range(2)}
        decision = class_decisions(invoices, two, names)[0]
        self.assertEqual(decision["class_source"], "default")
        self.assertEqual(decision["trip_class_votes"], {"3AxlesTruck": 1})
        for i, decision in class_decisions(invoices, links, names).items():
            self.assertEqual((decision["inferred_class"], decision["class_vote_scope"]), ("3AxlesTruck", "trip"))
            self.assertEqual(decision["trip_class_votes"], {"3AxlesTruck": 4})
        invoices.append(self.invoice(5, amount=Decimal("7")))
        links[5] = (self.event("5"), self.trip("T2"), 0, 1)
        names["5"] = rates
        unit = class_decisions(invoices, links, names)[5]
        self.assertEqual((unit["inferred_class"], unit["class_vote_scope"]), ("3AxlesTruck", "unit"))
        links[5] = (self.event("5"), self.trip("T2", fleet_axle_class="2AxlesTruck"), 0, 1)
        self.assertEqual(class_decisions(invoices, links, names)[5]["class_used"], "2AxlesTruck")

    def test_repriced_ticket_requires_both_endpoints_and_passage_time(self):
        raw = {"tagCost": "4", "start": {"id": "A", "timestamp": self.stamp-timedelta(minutes=5)},
               "end": {"id": "B", "timestamp": self.stamp}}
        original = self.event(distance_based=True, raw=raw)
        good = self.event("good", distance_based=True, raw=dict(raw, tagCost="2", licensePlateCost="3"))
        wrong_entry = self.event("wrong-entry", distance_based=True, raw=dict(raw, start={"id": "C", "timestamp": self.stamp}))
        wrong_time = dict(good, event_id="wrong-time", timestamp=self.stamp+timedelta(minutes=3))
        self.assertEqual(match_repriced_passages([original], [wrong_entry, wrong_time, good]),
                         {"E": (Decimal("2"), Decimal("3"))})
        self.assertEqual(match_repriced_passages([original], [good, dict(good, event_id="tie")]), {})

    def test_unbilled_reasons_and_unique_passage_accounting(self):
        invoices = [self.invoice(), self.invoice(1, entry_plaza="X42", toll_timestamp=self.stamp+timedelta(minutes=20))]
        at = lambda minutes: self.stamp+timedelta(minutes=minutes)
        events = [
            self.event("linked"), self.event("overlap", trip_id="OVERLAP"),
            self.event("out", timestamp=at(-1), plaza_id="11"),
            self.event("agency", timestamp=at(5), plaza_id="12", agency="OTHER"),
            self.event("free", timestamp=at(8), plaza_id="13", raw={"tagCost": "0"}),
            self.event("candidate", timestamp=at(20), plaza_id="14", plaza_name="Another Gate"),
            self.event("missing", timestamp=at(10), plaza_id="15"),
        ]
        artifacts = {}
        rows, unbilled = reconcile(invoices, events, [self.trip(), self.trip("OVERLAP")], [], "run", artifacts=artifacts,
                                   gps_points={"1027": [{"timestamp": at(20), "latitude": 30, "longitude": -97}]})
        self.assertEqual(rows[0]["matched_toll_event_id"], "linked")
        self.assertEqual({row["event_id"]: row["unbilled_reason"] for row in unbilled}, {
            "out": "outside_invoice_period", "agency": "agency_absent_from_invoices", "free": "zero_toll",
            "candidate": "unmapped_candidate_exists", "missing": "no_invoice_found",
        })
        self.assertEqual(artifacts["unique_passages"], artifacts["linked_passages"]+len(unbilled))
