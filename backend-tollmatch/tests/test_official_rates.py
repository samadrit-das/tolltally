import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reconciliation.official_rates import load_official_rates
from reconciliation.status_classifier import reconcile


class OfficialRateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rates = load_official_rates()

    def compare(self, agency, plaza, stamp="2025-10-10T15:00:00+00:00", *, axle=5,
                linked=True, method="tag", source="fleet", billed="10.00", direction=None):
        return self.rates.compare(
            {"agency": agency, "entry_plaza": plaza, "entry_direction": direction},
            datetime.fromisoformat(stamp), Decimal(billed),
            {"class_used": f"{axle}AxlesTruck", "class_source": source}, linked, method,
        )

    def test_historical_schedule_and_local_effective_date(self):
        texas = self.compare("HCTRA", "H13-CAMRO")
        self.assertEqual(texas["official_rate"], Decimal("6.54"))
        self.assertEqual(texas["official_rate_delta"], Decimal("3.46"))
        self.assertEqual(texas["official_rate_status"], "verified_difference")
        for stamp, status in [("2025-07-01T04:59:00+00:00", "no_applicable_schedule"),
                              ("2025-07-01T05:00:00+00:00", "verified_match")]:
            with self.subTest(stamp=stamp):
                result = self.compare("NTTA", "PGBW-SHGRD-03", stamp, billed="2.28")
                self.assertEqual(result["official_rate_status"], status)

    def test_requires_passage_class_billing_and_direction(self):
        for kwargs, status in [({"linked": False}, "passage_unverified"),
                               ({"source": "inferred"}, "class_unverified"),
                               ({"method": None}, "billing_unverified"),
                               ({}, "rate_conditions_unverified"),
                               ({"direction": "EB"}, "no_applicable_schedule"),
                               ({"direction": "WB"}, "verified_difference")]:
            with self.subTest(**kwargs):
                result = self.compare("PTC", "H 43", **kwargs)
                self.assertEqual(result["official_rate_status"], status)
        actual = self.compare("PTC", "H43", method="plate", direction="WB", billed="39.59")
        self.assertEqual(actual["official_rate_status"], "verified_match")

    def test_illinois_uses_local_day_and_overnight_rates(self):
        self.assertEqual(self.compare("ILTOLL", "89", "2025-10-11T02:59:00+00:00")["official_rate"], Decimal("8.15"))
        self.assertEqual(self.compare("ILTOLL", "89", "2025-10-11T03:00:00+00:00")["official_rate"], Decimal("6.10"))
        self.assertEqual(self.compare("ILTOLL", "89", axle=2)["official_rate_status"], "rate_unavailable_for_class_or_method")
        self.assertEqual(self.compare("ILTOLL", "326", method="plate")["official_rate_status"], "rate_conditions_unverified")

    def test_kansas_directional_gantry_and_published_segment_rounding(self):
        tag = self.compare("KTA", "KTA-KTA207WB", billed="1.10")
        plate = self.compare("KTA", "KTA-KTA207WB", method="plate", billed="2.20")
        self.assertEqual(tag["official_rate_status"], "verified_match")
        self.assertEqual(plate["official_rate_status"], "verified_match")
        wrong_direction = self.compare("KTA", "KTA-KTA207EB")
        self.assertEqual(wrong_direction["official_rate_status"], "no_applicable_schedule")

    def test_reconciliation_uses_verified_official_rate_as_expected(self):
        stamp = datetime(2025, 10, 10, 15, tzinfo=timezone.utc)
        invoice = {"record_id": "1", "source_index": 0, "transaction_id": "I", "unit": "U",
                   "agency": "HCTRA", "entry_plaza": "H13-CAMRO", "toll_timestamp": stamp,
                   "amount": Decimal("9"), "invoice_payment_method": "tag"}
        event = {"event_id": "E", "trip_id": "T", "unit_id": "U", "timestamp": stamp,
                 "plaza_id": "10", "plaza_name": "H13-CAMRO", "agency": "HCTRA", "raw": {"tagCost": "9"}}
        trip = {"trip_id": "T", "vehicle_id": "U", "tollguru_type": "5AxlesTruck",
                "fleet_axle_class": "4AxlesTruck", "start": stamp, "end": stamp}
        rows, _ = reconcile([invoice], [event], [trip], [], "run", official_rates=self.rates)
        row = rows[0]
        self.assertEqual(row["matched_toll_event_id"], "E")
        self.assertEqual(row["reason_code"], "official_rate_overcharge")
        self.assertEqual(row["expected_rate"], Decimal("6.54"))
        self.assertEqual(row["delta"], Decimal("2.46"))


if __name__ == "__main__":
    unittest.main()
