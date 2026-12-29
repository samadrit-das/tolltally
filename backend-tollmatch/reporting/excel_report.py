from collections import Counter
import csv
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from bson.decimal128 import Decimal128
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reconciliation.status_classifier import MISMATCH_STATUSES

RECONCILIATION_COLUMNS = [
    "run_id", "transaction_id", "unit_id", "tag_no", "agency", "toll_timestamp",
    "posting_date", "entry_plaza", "exit_plaza", "billed_amount", "calculated_amount",
    "delta", "status", "match_type", "invoice_payment_method", "tag_rate", "plate_rate",
    "matched_trip_id", "matched_toll_event_id", "matched_plaza",
    "match_time_difference_seconds", "gps_confirmed", "gps_distance_meters", "expected_rate",
    "plaza_evidence", "default_vehicle_class", "vehicle_type_source", "duplicate_candidate_event_id",
    "duplicate_of_transaction_id", "match_reason_code", "match_reason",
    "subtype", "reason_code", "confidence", "disputable", "billing_method_assumed",
    "class_used", "class_source", "inferred_class", "class_vote_scope",
    "trip_class_votes", "unit_class_votes", "plaza_map_id", "plaza_map_unverified",
    "official_rate_status", "official_rate_class", "official_tag_rate", "official_plate_rate",
    "official_rate", "official_rate_delta", "official_rate_sources",
]

def generate_csv(path, reconciliation):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, RECONCILIATION_COLUMNS)
        writer.writeheader()
        for row in reconciliation:
            cells = {key: row.get(key) for key in RECONCILIATION_COLUMNS}
            for key in ("trip_class_votes", "unit_class_votes"):
                if cells[key] is not None:
                    cells[key] = json.dumps(cells[key], sort_keys=True)
            for key in ("toll_timestamp", "posting_date"):
                value = cells[key]
                if isinstance(value, datetime):
                    if value.utcoffset() is None:
                        value = value.replace(tzinfo=timezone.utc)
                    cells[key] = value.astimezone(timezone.utc).isoformat()
            writer.writerow(cells)
    return str(path)


def excel_value(value):
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, default=str)
    if isinstance(value, Decimal128):
        return value.to_decimal()
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def total_amount(rows, field):
    return sum((excel_value(row.get(field)) or Decimal(0) for row in rows), Decimal(0))


def generate(path, reconciliation, unbilled, quality, trips, run):
    wb=Workbook(); ws=wb.active; ws.title="Reconciliation"
    cols=RECONCILIATION_COLUMNS
    ws.append(cols)
    for r in reconciliation: ws.append([excel_value(r.get(c)) for c in cols])
    summary=wb.create_sheet("Summary"); counts=Counter(r["status"] for r in reconciliation)
    billed=total_amount(reconciliation,"billed_amount")
    matchedcalc=total_amount(reconciliation,"calculated_amount")
    mismatch_amount=total_amount((r for r in reconciliation if r["status"] in MISMATCH_STATUSES),"delta")
    summary.append(["Metric","Value"])
    metrics={"Total invoice lines":len(reconciliation),"Total billed amount":billed,"Total calculated amount for matched comparisons":matchedcalc,
             "Matched count":counts["Matched"],"Matched percentage":(counts["Matched"]/len(reconciliation) if reconciliation else 0),
             "Needs review count":counts["Review"],"Refund count":counts["Refund"],
             "Mismatch count":sum(counts[status] for status in MISMATCH_STATUSES),"Mismatch amount":mismatch_amount}
    for status in sorted(MISMATCH_STATUSES):
        metrics[f"{status} count"] = counts[status]
        metrics[f"{status} amount"] = total_amount((r for r in reconciliation if r["status"] == status), "billed_amount")
    metrics.update({"No GPS count":counts["No GPS"], "Unbilled toll event count":len(unbilled),
                    "Unbilled toll amount":total_amount(unbilled,"amount")})
    for k,v in metrics.items():
        summary.append([k,v])
        if k == "Matched percentage":
            summary.cell(summary.max_row, 2).number_format = "0.0%"
    ue=wb.create_sheet("Unbilled Tolls"); ucols=sorted({k for row in unbilled for k in row if k!="raw"})
    if ucols:
        ue.append(ucols)
        for row in unbilled:
            ue.append([excel_value(row.get(key)) for key in ucols])
    dq=wb.create_sheet("Data Quality"); dq.append(["Issue Type","Count"])
    for k,v in quality.items(): dq.append([k,v])
    dq.append([]); qcols=sorted({k for row in run.get("quality_rows",[]) for k in row})
    if qcols:
        dq.append(qcols)
        for row in run["quality_rows"]:
            dq.append([excel_value(row.get(key)) for key in qcols])
    tw=wb.create_sheet("Trips"); tcols=["trip_id","vehicle_id","start","end","distance_km","vehicle_class","tollguru_type",
                                       "vehicle_type_source","pricing_status","calculated_cost",
                                       "origin_stay_id","dest_stay_id","origin_facility_id","dest_facility_id",
                                       "driving_seconds","idle_seconds","gps_gap_count","gps_gap_seconds",
                                       "low_speed_ping_count","ignition_off_ping_count","gps_points"]
    tw.append(tcols)
    for trip in trips:
        values = [trip.get(key) for key in tcols[:-1]]
        values.append(trip.get("gps_point_count", len(trip.get("gps_points") or [])))
        tw.append([excel_value(value) for value in values])
    for sheet in wb.worksheets:
        sheet.freeze_panes="A2"; sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]: cell.font=Font(bold=True,color="FFFFFF"); cell.fill=PatternFill("solid",fgColor="244062")
        for column in sheet.columns:
            letter=column[0].column_letter; width=min(55,max(12,max(len(str(c.value or "")) for c in column)+2)); sheet.column_dimensions[letter].width=width
    Path(path).parent.mkdir(parents=True,exist_ok=True); wb.save(path); return str(path)
