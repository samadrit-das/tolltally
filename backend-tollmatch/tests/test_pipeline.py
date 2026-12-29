import csv
import sys
import unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from bson.decimal128 import Decimal128
from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from reconciliation.status_classifier import reconcile, delta
from trip_processing.trip_adapter import engine_module, reconstruct, ticket_bridge_pricing
from trip_processing.trip_processor import process_trips
from toll_processing.toll_calculator import detect_toll_events, price_trip
from quality.data_quality import QualityLog
from ingestion.invoice_ingestion import load_invoice_records, load_invoice_timezones
from reporting.excel_report import generate, generate_csv

class PipelineTests(unittest.TestCase):
    def test_mongo_auto_discovers_invoice_collection_with_fleets_headers(self):
        from unittest.mock import MagicMock
        from database.mongodb import Store

        gps = MagicMock()
        gps.find.return_value.limit.return_value = [{"unit": "1027", "latitude": 30.0}]
        invoices = MagicMock()
        invoices.find.return_value.limit.return_value = [
            {"Txn ID": "1234", "Tag/Plate ID": "00127", "Tolls paid": "2.50"},
        ]
        invoices.estimated_document_count.return_value = 1
        db = MagicMock()
        db.list_collection_names.return_value = ["gps_points", "tollmatch_invoices_raw"]
        db.__getitem__.side_effect = {"gps_points": gps, "tollmatch_invoices_raw": invoices}.__getitem__
        client = MagicMock()
        client.__getitem__.return_value = db
        client.list_database_names.return_value = ["tollmatch"]

        self.assertEqual(Store.discover_invoice_collection(client, "tollmatch"),
                         ("tollmatch", "tollmatch_invoices_raw", 1, ["Txn ID", "Tag/Plate ID", "Tolls paid"]))

    def test_october_invoice_profile_reinterprets_clock_and_preserves_real_offsets(self):
        rules = load_invoice_timezones(ROOT / "ingestion" / "october_invoice_timezones.json")
        rows = [
            {"agency": "HCTRA", "toll_timestamp": "2025-10-09T22:15:27Z"},
            {"agency": "NCTA", "toll_timestamp": "2025-10-09T22:15:27Z"},
            {"agency": "HCTRA", "toll_timestamp": "2025-11-10T22:15:27"},
            {"agency": "HCTRA", "toll_timestamp": "2025-10-09T22:15:27-04:00"},
            {"agency": "ITRCC", "entry_plaza": "VAL", "toll_timestamp": "2025-10-09T22:15:27Z"},
            {"agency": "ITRCC", "entry_plaza": "EPT", "toll_timestamp": "2025-10-09T22:15:27Z"},
            {"agency": "unmapped", "toll_timestamp": "2025-10-09T22:15:27Z"},
        ]
        parsed, _ = load_invoice_records(rows, QualityLog("run"),
                                         headers=["agency","entry_plaza","toll_timestamp"], timezones=rules)
        self.assertEqual([row["toll_timestamp"].isoformat() if row["toll_timestamp"] else None for row in parsed], [
            "2025-10-10T03:15:27+00:00", "2025-10-10T02:15:27+00:00",
            "2025-11-11T04:15:27+00:00", "2025-10-10T02:15:27+00:00",
            "2025-10-10T03:15:27+00:00", "2025-10-10T02:15:27+00:00", None,
        ])
        self.assertEqual([row["toll_timezone"] for row in parsed], [
            "America/Chicago", "America/New_York", "America/Chicago", "America/Chicago",
            "America/Chicago", "America/Indiana/Indianapolis", None,
        ])
        reparsed, _ = load_invoice_records(parsed[:1], QualityLog("run"), timezones=rules)
        self.assertEqual(reparsed[0]["toll_timestamp"], parsed[0]["toll_timestamp"])

    def test_tollguru_receives_five_axles_and_ticket_exit_time_is_retained(self):
        from unittest.mock import patch
        engine = engine_module()
        reply = {"ok": True, "response": {"route": {"tolls": [{
            "type": "ticketSystem2", "tagCost": 12.50,
            "start": {"name": "Entry", "timestamp_formatted": "2025-10-10T03:10:00Z"},
            "end": {"id": 7, "name": "Exit", "timestamp_formatted": "2025-10-10T03:15:27Z"},
        }]}}}
        with patch.dict(sys.modules, {"trip_engine": engine}), patch.object(engine, "send_tollguru", return_value=reply) as send:
            events, status = price_trip({"vehicle_id": "1027", "trip_id": "trip", "tollguru_type": "5AxlesTruck",
                                         "gps_points": [{"latitude": 30, "longitude": -98, "timestamp": "2025-10-10T03:10:00Z"}]},
                                        "run", "unused", "unused")
        self.assertEqual(send.call_args.args[1], "5AxlesTruck")
        self.assertEqual(status["status"], "completed")
        self.assertEqual(events[0]["timestamp"], datetime(2025, 10, 10, 3, 15, 27, tzinfo=timezone.utc))
        self.assertEqual((events[0]["entry_plaza"], events[0]["exit_plaza"]), ("Entry", "Exit"))

    def test_priced_long_stop_rejoins_and_invoice_links_to_the_recovered_ticket(self):
        from unittest.mock import patch

        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        rows = [
            {"vehicle_id": "u1", "latitude": lat, "longitude": -74,
             "timestamp": (base + timedelta(minutes=minute)).isoformat()}
            for minute, lat in [(0, 40), (2, 40.007), (4, 40.014),
                                (504, 40.0145), (506, 40.022), (508, 40.029)]
        ]
        ticket = {
            "type": "ticket", "tagCost": 12.50,
            "start": {"id": "entry", "name": "Entry", "timestamp": rows[1]["timestamp"]},
            "end": {"id": "exit", "name": "Exit", "timestamp": rows[4]["timestamp"], "lat": 40.0224, "lng": -74},
        }
        engine = engine_module()
        original = reconstruct({"u1": rows})
        self.assertEqual(len(original), 2)
        with TemporaryDirectory() as temp:
            factory = ticket_bridge_pricing("https://example.invalid", "test", temp)
            reply = {"http_status": 200, "ok": True, "response": {"route": {"tolls": [ticket]}}}
            with patch.object(engine, "send_tollguru", return_value=reply) as send:
                merged, = reconstruct({"u1": rows}, {"u1": {"vehicle_type": "5AxlesTruck"}}, bridge_pricing=factory)
                events, meta = price_trip(merged, "run", "https://example.invalid", "test")
                send.assert_called_once()
            self.assertEqual(merged["trip_id"], original[0]["trip_id"])
            self.assertEqual(len(merged["gps_points"]), len(rows))
            self.assertEqual(meta["status"], "completed")
            reconciled, unbilled = reconcile([{
                "unit": "u1", "record_id": "invoice", "source_index": 0,
                "transaction_id": "txn", "amount": Decimal("12.50"), "exit_plaza": "Exit",
                "entry_plaza": "Entry", "toll_entry_timestamp": datetime.fromisoformat(rows[1]["timestamp"]),
                "toll_timestamp": datetime.fromisoformat(rows[4]["timestamp"]),
                "invoice_payment_method": "tag",
            }], events, [merged], [], "run")
            self.assertEqual(reconciled[0]["status"], "Matched")
            self.assertEqual(reconciled[0]["match_type"], "gps-rate")
            self.assertEqual(reconciled[0]["matched_trip_id"], merged["trip_id"])
            self.assertEqual(reconciled[0]["matched_toll_event_id"], events[0]["event_id"])
            self.assertFalse(unbilled)
            wrong_entry = {**reconciled[0], "unit": "u1", "amount": Decimal("12.50"),
                           "toll_entry_timestamp": base-timedelta(hours=1)}
            rejected, _ = reconcile([wrong_entry], events, [merged], [], "run")
            self.assertEqual((rejected[0]["status"], rejected[0]["subtype"]), ("Unmatched", "unverified"))

    def test_fleets_invoice_fields_and_reconciliation_csv(self):
        raw = {"Txn ID": "1234", "Tag/Plate ID": "00127", "Unit": "1027",
               "Tolls paid": "2.50", "Expected": "2.00", "Entry": "Gate A",
               "Exit": "Gate B", "Entry time": "2025-08-18T17:00:00Z",
               "Exit time": "2025-08-18T17:10:00Z", "Post date": "2025-08-20"}
        invoices, stats = load_invoice_records([raw], QualityLog("run"))
        invoice = invoices[0]
        self.assertEqual(stats["invalid_rows"], 0)
        self.assertEqual(invoice["transaction_id"], "1234")
        self.assertEqual(invoice["tag_no"], "00127")
        self.assertEqual(invoice["toll_timestamp"], datetime(2025, 8, 18, 17, 10, tzinfo=timezone.utc))
        self.assertEqual((invoice["entry_plaza"], invoice["exit_plaza"]), ("Gate A", "Gate B"))
        rows, _ = reconcile(invoices, [], [], [], "run")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "reconciliation.csv"
            generate_csv(path, rows)
            with path.open(newline="", encoding="utf-8") as stream:
                row, = csv.DictReader(stream)
            self.assertEqual(row["billed_amount"], "2.50")
            self.assertEqual(row["toll_timestamp"], "2025-08-18T17:10:00+00:00")
            self.assertEqual(row["status"], "No GPS")
            self.assertEqual(row["delta"], "")

    def test_excel_export_writes_timezone_aware_timestamps_as_utc(self):
        timestamp = datetime(2026, 1, 2, 1, 30, tzinfo=timezone(timedelta(hours=2)))
        expected = datetime(2026, 1, 1, 23, 30)
        invoice = {"status": "Matched", "toll_timestamp": timestamp}
        event = {"timestamp": timestamp}
        issue = {"processing_timestamp": timestamp}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.xlsx"
            generate(path, [invoice], [event], {}, [], {"quality_rows": [issue]})
            workbook = load_workbook(path)
            try:
                self.assertEqual(workbook["Reconciliation"]["F2"].value, expected)
                self.assertEqual(workbook["Unbilled Tolls"]["A2"].value, expected)
                self.assertEqual(workbook["Data Quality"]["A4"].value, expected)
                self.assertEqual(event["timestamp"], timestamp)
            finally:
                workbook.close()

    def test_excel_export_writes_saved_bson_rates_and_totals_as_numbers(self):
        invoice = {"status": "Unmatched", "billed_amount": Decimal128("9.50"),
                   "calculated_amount": Decimal128("7"), "delta": Decimal128("2.50"),
                   "tag_rate": Decimal128("7"), "plate_rate": Decimal128("9.50")}
        event = {"amount": Decimal128("1.25")}
        trip = {"calculated_cost": Decimal128("7")}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.xlsx"
            generate(path, [invoice], [event], {}, [trip], {})
            workbook = load_workbook(path, read_only=True)
            try:
                headers, values = workbook["Reconciliation"].values
                row = dict(zip(headers, values))
                self.assertEqual((row["tag_rate"], row["plate_rate"]), (7, 9.5))
                self.assertEqual(workbook["Trips"]["J2"].value, 7)
                self.assertEqual(workbook["Unbilled Tolls"]["A2"].value, 1.25)
                summary = dict(workbook["Summary"].values)
                self.assertEqual(summary["Total billed amount"], 9.5)
                self.assertEqual(summary["Mismatch amount"], 2.5)
                self.assertEqual(summary["Unbilled toll amount"], 1.25)
            finally:
                workbook.close()

    def test_trip_adapter_calls_existing_segmentation(self):
        engine=engine_module(); points=[]
        start=datetime(2026,1,1,23,50,tzinfo=timezone.utc)
        for i in range(4):
            points.append({"vehicle_id":"u1","latitude":37.0,"longitude":-122+i*.01,
                           "timestamp":(start+timedelta(minutes=10*i)).isoformat()})
        raw,cleaning=engine.clean_points(points,"u1")
        expected=engine.split_vehicle(raw,"u1",{"vehicle_type":"5AxlesTruck"},[],min_trip_km=1.0)["trips"]
        actual=reconstruct({"u1":points})
        self.assertEqual([x["trip_id"] for x in actual],[x["trip_id"] for x in expected])
        self.assertEqual(actual[0]["tollguru_type"], "5AxlesTruck")
        self.assertEqual(reconstruct({"u1": points}, {"u1": {"vehicle_type": "4AxlesTruck"}})[0]["tollguru_type"], "4AxlesTruck")
        self.assertTrue(actual[0]["start"].startswith("2026-01-01T23"))
        self.assertTrue(actual[0]["end"].startswith("2026-01-02T00"))

    def test_gap_quality_does_not_change_trip_engine_segmentation(self):
        start=datetime(2026,1,1,tzinfo=timezone.utc)
        grouped={"u1":[{"vehicle_id":"u1","latitude":37,"longitude":-122+i*.01,"timestamp":(start+timedelta(minutes=10*i)).isoformat()} for i in range(3)]}
        q=QualityLog("r"); trips,gaps=process_trips(grouped,{"u1":{"vehicle_type":"3AxlesTruck"}},"r",q,5)
        self.assertEqual(len(trips),1); self.assertEqual(len(gaps),2)

    def test_plaza_radius_detector_requires_configured_zone(self):
        points=[{"latitude":37,"longitude":-122,"timestamp":"2026-01-01T00:00:00Z"}]
        zones=[{"plaza_id":"p","plaza_name":"Gate","location":{"latitude":37,"longitude":-122},"radius_m":100}]
        self.assertEqual(detect_toll_events(points,zones)[0]["plaza_id"],"p")
        self.assertEqual(detect_toll_events(points,[]),[])

    def test_invoice_toll_date_and_duplicate_delta(self):
        t=datetime(2026,1,2,tzinfo=timezone.utc)
        event={"event_id":"e","unit_id":"u","timestamp":t.isoformat(),"plaza_name":"Gate","raw":{"tagCost":"2.50","licensePlateCost":"2.50"},"trip_id":"trip","gps_confirmed":True}
        base={"unit":"u","toll_timestamp":t,"amount":Decimal("2.50"),"entry_plaza":"Gate","exit_plaza":None,"tag_no":"007"}
        invs=[dict(base,record_id="1",source_index=0,transaction_id="a",invoice_payment_method="tag"),
              dict(base,record_id="2",source_index=1,transaction_id="b",invoice_payment_method="plate")]
        trip={"trip_id":"trip","vehicle_id":"u","start":t-timedelta(minutes=5),"end":t+timedelta(minutes=5),
              "tollguru_type":"5AxlesTruck","vehicle_type_source":"default"}
        rows,unbilled=reconcile(invs,[event],[trip],[],"r")
        self.assertEqual([r["status"] for r in rows],["Matched","Duplicate"])
        self.assertEqual(rows[1]["delta"],Decimal("2.50")); self.assertEqual(unbilled,[])

    def test_plate_match_requires_a_linked_passage(self):
        t = datetime(2025, 10, 8, 11, 34, 59, tzinfo=timezone.utc)
        raw = {"unit": "unit", "transaction_id": "id", "amount": "2.28", "tag_no": "tag",
               "agency": "NTTA", "entry_plaza": "SHGRD", "toll_loc_name_start": "Shady Grove Road (SHGRD)",
               "toll_datetime": t.isoformat()}
        event = {"event_id": "e", "trip_id": "trip", "unit_id": "unit", "timestamp": t,
                 "plaza_name": "Shady Grove Road (SHGRD)", "raw": {"tollAgencyAbbr": ["NTTA"], "tagCost": "1.14", "licensePlateCost": "2.28"}}
        trip = {"trip_id": "trip", "vehicle_id": "unit", "start": t-timedelta(minutes=5),
                "end": t+timedelta(minutes=5), "tollguru_type": "5AxlesTruck",
                "gps_points": [{"timestamp": t, "latitude": 32.8, "longitude": -97.0}]}
        for fields, kind, expected in [
            ({}, "plate-overcharge", Decimal("1.14")),
            ({"payment_method": "pay by plate"}, "plate-overcharge", Decimal("1.14")),
            ({"payment_method": "tag"}, "plate-overcharge", Decimal("1.14")),
            ({"payment_method": "pay by plate", "agency": "OTHER"}, "unmatched", None),
            ({"payment_method": "pay by plate", "toll_loc_name_start": "Unrelated Gate"}, "unmatched", None),
        ]:
            with self.subTest(fields=fields):
                invoices, _ = load_invoice_records([{**raw, **fields}], QualityLog("r"))
                rows, _ = reconcile(invoices, [event], [trip], [], "r")
                self.assertEqual((rows[0]["match_type"], rows[0]["calculated_amount"]), (kind, expected))
                self.assertEqual(rows[0]["billing_method_assumed"], not fields)
                self.assertFalse(rows[0]["disputable"])

    def test_normalized_october_row_uses_original_invoice_clock(self):
        profile = Path(__file__).resolve().parents[1] / "ingestion" / "october_invoice_timezones.json"
        row = {"transaction_id": "id", "unit": "u", "agency": "NTTA", "entry_plaza": "SHGRD",
               "toll_timestamp": datetime(2025, 10, 8, 11, 34, 59, tzinfo=timezone.utc), "amount": "2.28",
               "raw": {"entry_time": "2025-10-08 06:34:59+00:00", "toll_loc_name_start": "Shady Grove"}}
        invoices, _ = load_invoice_records([row], QualityLog("r"), timezones=load_invoice_timezones(profile))
        self.assertEqual(invoices[0]["toll_timestamp"], row["toll_timestamp"])
        self.assertEqual(invoices[0]["entry_location_name"], "Shady Grove")

    def test_equal_rate_alone_cannot_establish_a_plaza_mapping(self):
        utc = datetime(2026, 1, 2, 1, 4, tzinfo=timezone.utc)
        invoices, _ = load_invoice_records([{
            "transaction_id": "x", "unit": "u", "agency": "NTTA", "amount": "2.50",
            "toll_datetime": "", "toll_timestamp": "2026-01-01T19:04:00-06:00",
            "entry_plaza": "X42",
        }], QualityLog("r"))
        trip = {"trip_id": "t", "vehicle_id": "u", "start": utc-timedelta(minutes=10),
                "end": utc+timedelta(minutes=10), "tollguru_type": "5AxlesTruck",
                "gps_points": [{"timestamp": utc, "latitude": 32.8, "longitude": -97.0}]}
        event = {"event_id": "e", "trip_id": "t", "unit_id": "u", "timestamp": utc,
                 "plaza_name": "Other Provider Name", "agency": "NTTA", "gps_confirmed": True,
                 "raw": {"id": "p", "tagCost": "2.50"}}
        artifacts = {}
        rows, _ = reconcile(invoices, [event], [trip], [], "r", artifacts=artifacts)
        self.assertEqual(rows[0]["toll_timestamp"], utc)
        self.assertEqual((rows[0]["match_type"], rows[0]["subtype"]), ("unmatched", "unverified"))
        self.assertTrue(rows[0]["plaza_map_unverified"])
        self.assertEqual(artifacts["plaza_maps"][0]["agreeing_rows"], 1)
        self.assertFalse(rows[0]["gps_confirmed"])

        for options in ([dict(event, agency="OTHER")],
                        [dict(event, timestamp=utc+timedelta(minutes=7))],
                        [event, dict(event, event_id="e2", timestamp=utc+timedelta(seconds=5))]):
            with self.subTest(options=options):
                rows, _ = reconcile(invoices, options, [trip], [], "r")
                self.assertEqual(rows[0]["match_type"], "unmatched")

    def test_gps_rate_requires_observation_at_invoice_time_and_plate_can_be_assumed(self):
        utc = datetime(2026, 1, 2, 1, 4, tzinfo=timezone.utc)
        trip = {"trip_id": "t", "vehicle_id": "u", "start": utc-timedelta(minutes=10),
                "end": utc+timedelta(minutes=10), "tollguru_type": "5AxlesTruck"}
        event = {"event_id": "e", "trip_id": "t", "unit_id": "u", "timestamp": utc-timedelta(minutes=4),
                 "plaza_name": "Gate", "agency": "NTTA", "gps_confirmed": True,
                 "gps_observed_at": utc-timedelta(minutes=7), "raw": {"tagCost": "2.50", "licensePlateCost": "5.00"}}
        invoice = {"record_id": "x", "source_index": 0, "transaction_id": "x", "unit": "u",
                   "toll_timestamp": utc, "entry_plaza": "Gate", "agency": "NTTA", "amount": Decimal("2.50")}
        rows, _ = reconcile([invoice], [event], [trip], [], "r")
        self.assertEqual(rows[0]["match_type"], "rate")
        rows, _ = reconcile([invoice], [dict(event, gps_observed_at=utc)], [trip], [], "r")
        self.assertEqual(rows[0]["match_type"], "gps-rate")
        plate = dict(invoice, amount=Decimal("5.00"), invoice_payment_method="plate")
        rows, _ = reconcile([plate], [event], [trip], [], "r")
        self.assertEqual((rows[0]["match_type"], rows[0]["delta"]), ("plate-overcharge", Decimal("2.50")))
        rows, _ = reconcile([dict(plate, invoice_payment_method=None)], [event], [trip], [], "r")
        self.assertEqual(rows[0]["match_type"], "plate-overcharge")
        self.assertTrue(rows[0]["billing_method_assumed"])
        self.assertFalse(rows[0]["disputable"])

    def test_verified_transaction_finding_supplies_specialized_status_and_expected_rate(self):
        utc = datetime(2026, 1, 2, 1, 4, tzinfo=timezone.utc)
        invoice = {"record_id": "x", "source_index": 0, "transaction_id": "x", "unit": "u",
                   "toll_timestamp": utc, "entry_plaza": "Gate", "agency": "NTTA", "amount": Decimal("7.50")}
        evidence = {("NTTA", "x"): {"verified": True, "source": "Reviewed agency ticket",
                                   "finding": "max-toll", "expected_rate": "2.50"}}
        trip = {"trip_id": "t", "vehicle_id": "u", "start": utc, "end": utc, "tollguru_type": "5AxlesTruck"}
        event = {"event_id": "e", "trip_id": "t", "unit_id": "u", "timestamp": utc, "plaza_name": "Gate"}
        rows, _ = reconcile([invoice], [event], [trip], [], "r", evidence=({}, evidence, []))
        self.assertEqual((rows[0]["status"], rows[0]["match_type"], rows[0]["delta"]),
                         ("Max Toll", "max-toll", Decimal("5.00")))

    def test_invoice_ids_preserve_text_and_local_clock_requires_unambiguous_timezone(self):
        profile = Path(__file__).resolve().parents[1] / "ingestion" / "october_invoice_timezones.json"
        timezone_rules = load_invoice_timezones(profile)
        raw = {"transaction_id": "000042", "unit": 8555.0, "tag_no": "0007", "agency": "NTTA",
               "entry_plaza": "0012", "amount": "2.28", "toll_datetime": "2025-11-02 01:30:00+00:00"}
        invoices, _ = load_invoice_records([raw], QualityLog("r"), timezones=timezone_rules)
        invoice = invoices[0]
        self.assertEqual(tuple(invoice[key] for key in ("transaction_id", "unit", "tag_no", "entry_plaza")),
                         ("000042", "8555", "0007", "0012"))
        self.assertIsNone(invoice["toll_timestamp"])
        naive = dict(raw, toll_datetime="2025-10-08 06:34:59")
        invoices, _ = load_invoice_records([naive], QualityLog("r"))
        self.assertIsNone(invoices[0]["toll_timestamp"])
        invoices, _ = load_invoice_records([naive], QualityLog("r"), timezones=timezone_rules)
        self.assertEqual(invoices[0]["toll_timestamp"], datetime(2025, 10, 8, 11, 34, 59, tzinfo=timezone.utc))

    def test_verified_plaza_misread_requires_all_nearby_points_to_be_over_two_km_away(self):
        t = datetime(2025, 10, 10, 3, 15, 27, tzinfo=timezone.utc)
        inv = {"record_id": "one", "source_index": 0, "transaction_id": "one", "unit": "1027",
               "toll_timestamp": t, "entry_plaza": "13C-BLUNB", "agency": "HCTRA", "amount": Decimal("27.81")}
        first = {"timestamp": t-timedelta(seconds=30), "latitude": 30.0, "longitude": -97.76}
        last = dict(first, timestamp=t+timedelta(seconds=30))
        rows, _ = reconcile([inv], [], [], [], "r", gps_points={"1027": [first]})
        self.assertEqual(rows[0]["match_reason_code"], "gps_away_from_plaza")
        rows, _ = reconcile([inv], [], [], [], "r", gps_points={"1027": [first, last]})
        self.assertEqual(rows[0]["match_reason_code"], "gps_away_from_plaza")
        self.assertGreater(rows[0]["gps_distance_meters"], 10000)
        near = dict(last, latitude=29.814557, longitude=-97.761253)
        rows, _ = reconcile([inv], [], [], [], "r", gps_points={"1027": [first, near]})
        self.assertEqual((rows[0]["match_type"], rows[0]["subtype"]), ("unmatched", "unverified"))

    def test_gap_transaction_is_no_gps_not_misread(self):
        t=datetime(2026,1,2,tzinfo=timezone.utc)
        inv={"record_id":"1","source_index":0,"transaction_id":"a","unit":"u","tag_no":"tag",
             "toll_timestamp":t,"amount":Decimal("5"),"entry_plaza":"Unknown Gate","exit_plaza":None}
        gap={"unit_id":"u","previous_timestamp":t-timedelta(minutes=5),"next_timestamp":t+timedelta(minutes=5)}
        rows,_=reconcile([inv],[],[{"unit_id":"u","vehicle_id":"u","start":t-timedelta(days=1),"end":t+timedelta(days=1)}],[gap],"r")
        self.assertEqual(rows[0]["status"],"No GPS")

    def test_october_examples_hold_conflicting_codes_and_confirm_gps_before_no_gps(self):
        t = datetime(2025, 10, 10, 3, 15, 27, tzinfo=timezone.utc)
        base = {"record_id": "invoice", "source_index": 0, "transaction_id": "248426292271335",
                "unit": "1027", "toll_timestamp": t, "agency": "HCTRA", "amount": Decimal("27.81"),
                "entry_plaza": "13C-BLUNB", "entry_location_name": "13c-blusb-01"}
        trip = {"trip_id": "trip", "vehicle_id": "1027", "start": t-timedelta(hours=1), "end": t+timedelta(hours=1)}
        event = {"event_id": "bluebonnet", "unit_id": "1027", "trip_id": "trip", "timestamp": t,
                 "plaza_name": "Bluebonnet Plaza", "raw": {"id": 112300800, "tollAgencyAbbr": ["TXTAG"]}}
        bluebonnet_gps = {"1027": [{"timestamp": t, "latitude": 29.814557, "longitude": -97.761253}]}
        rows, _ = reconcile([base], [event], [trip], [], "run", gps_points=bluebonnet_gps)
        self.assertEqual(rows[0]["match_reason_code"], "plaza_direction_conflict")
        self.assertIsNone(rows[0]["matched_toll_event_id"])

        edge = dict(base, unit="2894", transaction_id="198909306714010")
        rows, _ = reconcile([edge], [], [], [], "run")
        self.assertEqual(rows[0]["match_reason_code"], "no_gps_at_time")
        gps = {"2894": [{"timestamp": t, "latitude": 32.0, "longitude": -96.0}]}
        rows, _ = reconcile([edge], [], [], [], "run", gps_points=gps,
                            evidence=({}, {}, []))
        self.assertEqual(rows[0]["status"], "Unmatched")
        self.assertEqual(rows[0]["match_reason_code"], "plaza_direction_conflict")

        gap = {"unit_id": "S20046", "previous_timestamp": t-timedelta(minutes=20),
               "next_timestamp": t+timedelta(minutes=20)}
        gap_invoice = dict(base, transaction_id="304321201922010", unit="S20046", entry_plaza="Unknown",
                           entry_location_name=None)
        rows, _ = reconcile([gap_invoice], [], [dict(trip, vehicle_id="S20046")], [gap], "run")
        self.assertEqual(rows[0]["match_reason_code"], "no_gps_at_time")
        gps = {"S20046": [{"timestamp": t+timedelta(minutes=14), "latitude": 32.0, "longitude": -96.0}]}
        rows, _ = reconcile([gap_invoice], [], [dict(trip, vehicle_id="S20046")], [gap], "run", gps_points=gps)
        self.assertEqual((rows[0]["match_type"], rows[0]["subtype"]), ("unmatched", "unverified"))

    def test_assignment_prefers_full_coverage_and_holds_equal_alternatives(self):
        from reconciliation.assignment import unambiguous_assignments

        edges = {0: {"e1": 1, "e2": 2}, 1: {"e1": 3}}
        self.assertEqual(unambiguous_assignments(edges), ({0: "e2", 1: "e1"}, set()))
        tied = {0: {"e1": 1, "e2": 1}, 1: {"e1": 2, "e2": 2}}
        self.assertEqual(unambiguous_assignments(tied), ({}, {0, 1}))
        self.assertEqual(unambiguous_assignments({1: {"e": 0}, 0: {"e": 0}}), ({}, {0, 1}))

    def test_shady_grove_8425_uses_saved_rate_for_any_vehicle_class_source(self):
        t = datetime(2025, 10, 8, 11, 34, 59, tzinfo=timezone.utc)
        inv = {"record_id": "row", "source_index": 1, "transaction_id": "240263563640555",
               "unit": "8425", "agency": "NTTA", "amount": Decimal("2.28"), "toll_timestamp": t,
               "entry_plaza": "PGBW-SHGRD-03", "entry_location_name": "Shady Grove Road (SHGRD)"}
        event = {"event_id": "shady", "trip_id": "trip", "timestamp": t, "unit_id": "8425",
                 "plaza_name": "Shady Grove Road (SHGRD)", "gps_confirmed": True, "gps_distance_meters": 53,
                 "raw": {"tagCost": "2.28", "licensePlateCost": "4.56"}}
        trip = {"trip_id": "trip", "vehicle_id": "8425", "start": t-timedelta(hours=1),
                "end": t+timedelta(hours=1), "vehicle_type_source": "default", "tollguru_type": "5AxlesTruck"}
        billing = {("NTTA", inv["transaction_id"]): {"billing_method": "plate"}}
        tag = {"unit": "8425", "tag_no": "verified-tag", "agencies": ["NTTA"], "valid_from": "2025-10-01T00:00:00Z"}
        for source in ("default", "invoice_class", None, "unit_configuration"):
            with self.subTest(source=source):
                priced_trip = dict(trip, vehicle_type_source=source)
                rows, _ = reconcile([inv], [event], [priced_trip], [], "run")
                self.assertEqual((rows[0]["match_type"], rows[0]["expected_rate"]), ("gps-rate", Decimal("2.28")))
                self.assertEqual(rows[0]["class_source"], "default")
                self.assertEqual(rows[0]["gps_distance_meters"], 53)
                rows, _ = reconcile([dict(inv, amount=Decimal("4.56"))], [event],
                                    [priced_trip], [], "run", evidence=({}, billing, [tag]))
                self.assertEqual((rows[0]["match_type"], rows[0]["match_reason_code"]), ("plate-overcharge", "plate_rate_agrees"))
                self.assertEqual(rows[0]["expected_rate"], Decimal("2.28"))

    def test_delta_rules(self):
        self.assertEqual(delta("Matched",Decimal("4"),Decimal("3")),Decimal("1"))
        self.assertEqual(delta("No GPS",Decimal("4"),None),None)

    def test_reconcile_reports_progress(self):
        t=datetime(2026,1,2,tzinfo=timezone.utc)
        event={"event_id":"e1","unit_id":"u1","timestamp":t.isoformat(),"plaza_name":"Gate","amount":Decimal("3.00"),"trip_id":"t1"}
        inv={"record_id":"r1","source_index":0,"transaction_id":"tx1","unit":"u1","tag_no":"tag",
             "toll_timestamp":t,"amount":Decimal("3.00"),"entry_plaza":"Gate","exit_plaza":None}
        updates=[]
        reconcile([inv],[event],[{"trip_id":"t1","vehicle_id":"u1"}],[],"run1",progress=lambda d,tot: updates.append((d,tot)))
        self.assertEqual(updates,[(1,1)])

    def test_main_runs_gps_trips_save_pricing_then_invoice_match(self):
        from unittest.mock import patch
        import main as tm_main
        call_order=[]
        t=datetime(2026,1,2,10,0,tzinfo=timezone.utc)
        unit_summaries=[{"unit_id":"u1","raw_ids":["u1"],"gps_point_count":2,
                         "first_gps_timestamp":t,"last_gps_timestamp":t+timedelta(minutes=10),"gps_name":None}]
        field_map={"unit":"vehicle_id","latitude":"latitude","longitude":"longitude","gps_timestamp":"timestamp"}
        vehicle_source=[{"vehicle_id":"u1","vehicle_name":"Truck 101","vehicle_type":"3AxlesTruck"}]
        invoice_batches=[[{"_id":"i1","transaction_id":"tx1","unit":"u1","tag_no":"tag1","amount":"2.50","toll_datetime":t.isoformat(),"entry_plaza":"Gate"}]]
        fake_trip={"trip_id":"trip1","vehicle_id":"u1","start":t.isoformat(),"end":(t+timedelta(minutes=10)).isoformat(),
                   "vehicle_type_source":"unit_configuration","fleet_axle_class":"3AxlesTruck",
                   "distance_km":1.5,"vehicle_class":"truck3plus","tollguru_type":"3AxlesTruck",
                   "engine_warnings":[],"gps_points":[{"latitude":37.0,"longitude":-122.0,"timestamp":t.isoformat()}]}
        fake_event={"run_id":"test_run","event_id":"trip1:event:0","trip_id":"trip1","unit_id":"u1",
                    "plaza_name":"Gate","timestamp":t,"amount":Decimal("2.50"),"raw":{"tagCost":"2.50","licensePlateCost":"2.50"}}

        class FakeStore:
            def __init__(self,_uri,_db):
                self.saved_units=None
                self.saved_gps_copy=None
                self.saved_unit_trips=[]
                self.saved_pricing_stage=None
                self.saved_rec_batches=[]
                self.final_rec=None
            def update_run(self,_run_id,doc): call_order.append(f"update_run:{doc['stage']}")
            def save_units_stage(self,_run_id,unit_docs,gps_rows,run_doc,progress=None,clear_gps=True):
                call_order.append("save_units_stage")
                self.saved_units=unit_docs
                self.saved_gps_copy=gps_rows
                self.clear_gps=clear_gps
                if progress: progress(len(unit_docs)+len(gps_rows),len(unit_docs)+len(gps_rows))
                self.assert_stage=run_doc["stage"]
            def save_unit_trips(self,_run_id,unit_doc,trip_docs,_gaps,_q,run_doc):
                call_order.append("save_unit_trips")
                self.saved_unit_trips.append((unit_doc,trip_docs,run_doc.get("trip_progress")))
            def save_pricing_stage(self,_run_id,trip_docs,events,_resps,_q,run_doc,progress=None):
                call_order.append("save_pricing_stage")
                self.saved_pricing_stage=(trip_docs,events,run_doc["stage"])
                if progress: progress(len(trip_docs),len(trip_docs))
            def prepare_reconciliation_stage(self,_run_id,_run_doc,clear_invoices=True):
                call_order.append("prepare_reconciliation_stage")
                self.clear_invoices=clear_invoices
            def save_reconciliation_batch(self,_run_id,invs,rec):
                call_order.append("save_reconciliation_batch")
                self.saved_rec_batches.append((invs,rec))
            def finalize_reconciliation_stage(self,_run_id,unbilled,_q,run_doc):
                call_order.append("finalize_reconciliation_stage")
                self.final_rec=(unbilled,run_doc["status"])
            def reconciliation_for_run(self,_run_id):
                return [r for _invs,recs in self.saved_rec_batches for r in recs]
            def quality_for_run(self,_run_id): return []
            def close(self): call_order.append("close")
            detect_units_from_mongo=staticmethod(lambda *a,**k: (unit_summaries,field_map,vehicle_source,2))
            discover_invoice_collection=staticmethod(lambda *a,**k: ("tollmatch","tollmatch_invoices_raw",1,["transaction_id","unit","tag_no","amount","toll_datetime","entry_plaza"]))
            invoice_vehicle_classes=staticmethod(lambda *a,**k: {})
            compute_mongo_run_id=staticmethod(lambda *a,**k: "test_run")
            has_unit_index=staticmethod(lambda *a,**k: True)
            iter_unit_gps_batches=staticmethod(lambda *a,**k: iter([]))
            iter_invoice_batches=staticmethod(lambda *a,**k: iter(invoice_batches))

        holder={}
        def make_store(*a):
            s=FakeStore(*a); holder["store"]=s; return s
        class FakeClient:
            def __init__(self,*a,**k): pass
            def close(self): pass
            def __getitem__(self, _key): return self
            def find_one(self, *args): return None
        def fake_process(*a,**k):
            call_order.append(f"process_trips:w{k.get('workers')}:stream={k.get('gps_loader') is not None}")
            on_unit=k.get("on_unit_complete")
            if on_unit:
                on_unit("u1",[dict(fake_trip)],[],"completed",None,{"units_done":1,"units_left":0,"total_units":1,"trips":1,"gaps":0,"distance_km":1.5,"skipped_units":0,"failed_units":0,"unit_distance_km":1.5})
            return [dict(fake_trip)],[]
        def fake_price(trips,*a,**k):
            call_order.append("price_trips")
            trips[0]["tollguru"]={"status":"completed","reason":None,"trip_total":None,"raw_response":{"ok":True}}
            return [[fake_event]],[{"trip_id":"trip1","status":"completed","reason":None}]
        def fake_report(out,*a,**k):
            call_order.append("report"); return str(out)

        store_cls=type("S",(),{
            "__new__":lambda cls,*a: make_store(*a),
            "detect_units_from_mongo":FakeStore.detect_units_from_mongo,
            "discover_invoice_collection":FakeStore.discover_invoice_collection,
            "invoice_vehicle_classes":FakeStore.invoice_vehicle_classes,
            "compute_mongo_run_id":FakeStore.compute_mongo_run_id,
            "has_unit_index":FakeStore.has_unit_index,
            "iter_unit_gps_batches":FakeStore.iter_unit_gps_batches,
            "iter_invoice_batches":FakeStore.iter_invoice_batches,
        })
        with patch.object(tm_main,"MongoClient",FakeClient), \
             patch.object(tm_main,"Store",store_cls), \
             patch.object(tm_main,"confirm_saved_gps",return_value={}), \
             patch.object(tm_main,"process_trips",side_effect=fake_process), \
             patch.object(tm_main,"price_trips_parallel",side_effect=fake_price), \
             patch.object(tm_main,"generate_csv",side_effect=lambda out,*args: str(out)), \
             patch.object(tm_main,"generate",side_effect=fake_report):
            tm_main.main(["--run-id","test_run"])

        self.assertEqual(call_order,[
            "save_units_stage","process_trips:w4:stream=True","save_unit_trips","update_run:trips_saved",
            "price_trips","save_pricing_stage","prepare_reconciliation_stage","save_reconciliation_batch",
            "finalize_reconciliation_stage","report","close"
        ])
        s=holder["store"]
        self.assertEqual(s.saved_gps_copy,[])
        self.assertFalse(s.clear_gps)
        self.assertFalse(s.clear_invoices)
        self.assertEqual(s.saved_rec_batches[0][0],[])
        self.assertEqual(s.saved_units[0]["unit_id"],"u1")
        self.assertEqual(s.saved_units[0]["unit_name"],"Truck 101")
        self.assertEqual(s.saved_units[0]["trip_status"],"pending")
        self.assertEqual(s.saved_unit_trips[0][0]["trip_status"],"completed")
        self.assertEqual(s.saved_unit_trips[0][1][0]["pricing_status"],"pending")
        self.assertEqual(s.saved_unit_trips[0][1][0]["gps_points_ref"]["collection"],"tollmatch_gps_raw")
        self.assertIsNone(s.saved_unit_trips[0][1][0]["calculated_cost"])
        self.assertEqual(s.saved_pricing_stage[0][0]["pricing_status"],"completed")
        self.assertEqual(s.saved_pricing_stage[0][0]["calculated_cost"],Decimal("2.50"))
        self.assertEqual(s.saved_rec_batches[0][1][0]["status"],"Matched")
        self.assertEqual(s.final_rec[0],[])
        self.assertEqual(s.final_rec[1],"completed")

    def test_normalize_gps_batches_filters_and_deduplicates(self):
        from ingestion.gps_ingestion import normalize_gps_batches
        t=datetime(2026,1,2,10,0,tzinfo=timezone.utc)
        q=QualityLog("r")
        fmap={"unit":"vehicle_id","latitude":"lat","longitude":"lon","gps_timestamp":"ts"}
        batches=[
            [
                {"_id":1,"vehicle_id":"u1","lat":37.0,"lon":-122.0,"ts":t},
                {"_id":2,"vehicle_id":"u1","lat":37.0,"lon":-122.0,"ts":t},  # duplicate
                {"_id":3,"vehicle_id":"u1","lat":0.0,"lon":0.0,"ts":t+timedelta(minutes=5)},  # invalid coord
            ],
            [
                {"_id":4,"vehicle_id":"u1","lat":37.02,"lon":-122.02,"ts":"bad-time"},  # invalid ts
                {"_id":5,"vehicle_id":"u1","lat":37.01,"lon":-122.01,"ts":t+timedelta(minutes=10)},
            ],
        ]
        pts,stats=normalize_gps_batches(batches,"u1",q,field_map=fmap,now=t+timedelta(hours=1))
        self.assertEqual(len(pts),2)
        self.assertEqual(stats,{"received":5,"valid":2,"invalid":2,"duplicates":1})

    def test_normalize_gps_batches_requires_timezone_for_naive_local_times(self):
        from ingestion.gps_ingestion import normalize_gps_batches
        rows = [
            {"_id": 1, "unit": "u", "latitude": 37, "longitude": -122,
             "timestamp": "2026-01-02T10:00:00"},
            {"_id": 2, "unit": "u", "latitude": 37.01, "longitude": -122,
             "timestamp": "2026-01-02T10:00:00", "time_zone": "America/Chicago"},
            {"_id": 3, "unit": "u", "latitude": 37.03, "longitude": -122,
             "timestamp": "2026-11-01T01:30:00", "time_zone": "America/Chicago"},
        ]
        points, stats = normalize_gps_batches(
            [rows], "u", QualityLog("r"), now=datetime(2026, 11, 2, tzinfo=timezone.utc))
        self.assertEqual(stats, {"received": 3, "valid": 1, "invalid": 2, "duplicates": 0})
        self.assertEqual([point["timestamp"] for point in points], ["2026-01-02T16:00:00+00:00"])
        fallback, fallback_stats = normalize_gps_batches(
            [[{"_id": 4, "unit": "u", "latitude": 37.02, "longitude": -122,
               "timestamp": "2026-01-02T10:00:00"}]], "u", QualityLog("r"),
            now=datetime(2026, 1, 3, tzinfo=timezone.utc), default_timezone="America/Los_Angeles")
        self.assertEqual(fallback_stats["valid"], 1)
        self.assertEqual(fallback[0]["timestamp"], "2026-01-02T18:00:00+00:00")

    def test_process_trips_streams_gps_via_loader(self):
        start=datetime(2026,1,1,tzinfo=timezone.utc)
        loaded_units=[]
        def loader(unit_id,_local_q):
            loaded_units.append(unit_id)
            pts=[{"vehicle_id":unit_id,"latitude":37,"longitude":-122+j*.01,"timestamp":(start+timedelta(minutes=10*j)).isoformat()} for j in range(3)]
            return pts,{"received":3,"valid":3}
        q=QualityLog("r")
        configs={"u1":{"vehicle_type":"3AxlesTruck"},"u2":{"vehicle_type":"3AxlesTruck"}}
        trips,gaps=process_trips({},configs,"r",q,5,workers=4,units_list=["u1","u2"],
                                unit_point_counts={"u1":3,"u2":3},gps_loader=loader)
        self.assertEqual(sorted(loaded_units),["u1","u2"])
        self.assertEqual(len(trips),2)
        self.assertEqual(len(gaps),4)

    def test_duplicate_8555_is_independent_of_invoice_order(self):
        t=datetime(2026,1,2,tzinfo=timezone.utc)
        event={"event_id":"e1","unit_id":"8555","timestamp":t,"plaza_name":"Exit 43",
               "raw":{"tagCost":"30.36","licensePlateCost":"41.18"},"trip_id":"t1","gps_confirmed":True}
        base={"unit":"8555","tag_no":"007","toll_timestamp":t,"amount":Decimal("29.19"),"entry_location_name":"Exit 43","entry_plaza":"H43"}
        invoices = [dict(base,record_id="1",source_index=91,transaction_id="339188221122471"),
                    dict(base,record_id="2",source_index=2580,transaction_id="421808839653666")]
        trip={"trip_id":"t1","vehicle_id":"8555","start":t-timedelta(minutes=5),"end":t+timedelta(minutes=5)}
        for ordered in (invoices, list(reversed(invoices))):
            rows, unbilled = reconcile(ordered, [event], [trip], [], "r")
            by_id = {row["transaction_id"]: row for row in rows}
            self.assertEqual(by_id["339188221122471"]["matched_toll_event_id"], "e1")
            duplicate = by_id["421808839653666"]
            self.assertEqual(duplicate["status"], "Duplicate")
            self.assertEqual(duplicate["duplicate_of_transaction_id"], "339188221122471")
            self.assertIsNone(duplicate["matched_toll_event_id"])
            self.assertFalse(unbilled)

    def test_detect_units_extracts_names_and_ids(self):
        import main as tm_main
        grouped={
            "u1":[{"timestamp":"2026-01-01T00:00:00+00:00"},{"timestamp":"2026-01-01T01:00:00+00:00"}],
            "u2":[{"timestamp":"2026-01-01T02:00:00+00:00"}],
            "u3":[{"timestamp":"2026-01-01T03:00:00+00:00"}],
        }
        gps_rows=[{"unit":"u2","plate":"TX-202"}]
        configs={"u1":{"vehicle_name":"Truck Alpha","vehicle_type":"3AxlesTruck"}}
        docs=tm_main.detect_units(grouped,gps_rows,configs,"r1")
        by_id={d["unit_id"]:d for d in docs}
        self.assertEqual(by_id["u1"]["unit_name"],"Truck Alpha")
        self.assertEqual(by_id["u1"]["gps_point_count"],2)
        self.assertEqual(by_id["u2"]["unit_name"],"TX-202")
        self.assertEqual(by_id["u3"]["unit_name"],"u3")
        self.assertTrue(all(d["trip_status"]=="pending" for d in docs))

    def test_process_trips_parallel_4_workers_saves_each_vehicle(self):
        start=datetime(2026,1,1,tzinfo=timezone.utc)
        grouped={
            f"u{i}":[{"vehicle_id":f"u{i}","latitude":37,"longitude":-122+j*.01,"timestamp":(start+timedelta(minutes=10*j)).isoformat()} for j in range(3)]
            for i in range(1,6)
        }
        configs={f"u{i}":{"vehicle_type":"3AxlesTruck"} for i in range(1,5)}
        names={f"u{i}":f"Truck {i}" for i in range(1,6)}
        q=QualityLog("r")
        saved=[]
        def on_unit(unit_id,unit_trips,unit_gaps,status,error,snap):
            saved.append((unit_id,len(unit_trips),len(unit_gaps),status,snap["units_done"],snap["units_left"]))
        trips,gaps=process_trips(grouped,configs,"r",q,5,workers=4,unit_names=names,on_unit_complete=on_unit)
        self.assertEqual(len(saved),5)
        self.assertEqual([x[4] for x in saved],[1,2,3,4,5])
        self.assertEqual([x[5] for x in saved],[4,3,2,1,0])
        self.assertEqual(sum(1 for x in saved if x[3]=="skipped"),0)
        self.assertEqual(len(trips),5)
        self.assertEqual([t["vehicle_id"] for t in trips],["u1","u2","u3","u4","u5"])
        self.assertEqual(len(gaps),10)

    def test_process_trips_vehicle_batches_emit_stats(self):
        start=datetime(2026,1,1,tzinfo=timezone.utc)
        grouped={
            "u1":[{"vehicle_id":"u1","latitude":37,"longitude":-122+i*.01,"timestamp":(start+timedelta(minutes=10*i)).isoformat()} for i in range(3)],
            "u2":[{"vehicle_id":"u2","latitude":37,"longitude":-122+i*.01,"timestamp":(start+timedelta(minutes=10*i)).isoformat()} for i in range(3)],
            "u3":[{"vehicle_id":"u3","latitude":37,"longitude":-122+i*.01,"timestamp":(start+timedelta(minutes=10*i)).isoformat()} for i in range(3)],
        }
        configs={"u1":{"vehicle_type":"3AxlesTruck"},"u2":{"vehicle_type":"3AxlesTruck"}}
        q=QualityLog("r")
        seen=[]
        def on_batch(idx,total,units,batch_trips,batch_gaps,stats):
            seen.append((idx,total,list(units),len(batch_trips),len(batch_gaps),stats))
        trips,gaps=process_trips(grouped,configs,"r",q,5,batch_size=2,on_batch=on_batch)
        self.assertEqual(len(seen),2)
        self.assertEqual(seen[0][0:3],(1,2,["u1","u2"]))
        self.assertEqual(seen[0][3],2)
        self.assertEqual(seen[0][4],4)
        self.assertEqual(seen[0][5]["units_done"],2)
        self.assertEqual(seen[0][5]["skipped_units"],0)
        self.assertEqual(seen[1][0:3],(2,2,["u3"]))
        self.assertEqual(seen[1][3],1)
        self.assertEqual(seen[1][5]["batch_skipped"],0)
        self.assertEqual(seen[1][5]["skipped_units"],0)
        self.assertEqual(seen[1][5]["units_done"],3)
        self.assertEqual(seen[1][5]["total_units"],3)
        self.assertEqual(len(trips),3)
        self.assertEqual(len(gaps),6)

    def test_build_trip_docs_zero_toll_vs_missing_price(self):
        import main as tm_main
        base={"trip_id":"t1","vehicle_id":"u1","start":"2026-01-01T00:00:00Z","end":"2026-01-01T01:00:00Z","gps_points":[],"engine_warnings":[]}
        pending=tm_main.build_trip_docs([dict(base)],"r1")[0]
        self.assertEqual(pending["pricing_status"],"pending")
        self.assertIsNone(pending["calculated_cost"])
        zero=tm_main.build_trip_docs([dict(base,tollguru={"status":"completed","reason":None})],"r1",{"t1":[]})[0]
        self.assertEqual(zero["calculated_cost"],Decimal(0))
        missing=tm_main.build_trip_docs([dict(base,tollguru={"status":"completed","reason":None})],"r1",{"t1":[{"amount":None}]})[0]
        self.assertIsNone(missing["calculated_cost"])

if __name__=="__main__": unittest.main()
