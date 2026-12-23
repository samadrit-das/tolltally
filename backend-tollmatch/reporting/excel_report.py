from collections import Counter
import csv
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
    "delta", "status", "matched_trip_id", "matched_toll_event_id", "matched_plaza",
    "match_time_difference_seconds", "match_reason",
]

def generate_csv(path, reconciliation):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, RECONCILIATION_COLUMNS)
        writer.writeheader()
        for row in reconciliation:
            cells = {key: row.get(key) for key in RECONCILIATION_COLUMNS}
            for key in ("toll_timestamp", "posting_date"):
                value = cells[key]
                if isinstance(value, datetime):
                    if value.utcoffset() is None:
                        value = value.replace(tzinfo=timezone.utc)
                    cells[key] = value.astimezone(timezone.utc).isoformat()
            writer.writerow(cells)
    return str(path)

def generate(path, reconciliation, unbilled, quality, trips, run):
    wb=Workbook(); ws=wb.active; ws.title="Reconciliation"
    cols=RECONCILIATION_COLUMNS
    ws.append(cols)
    for r in reconciliation: ws.append([r.get(c) for c in cols])
    summary=wb.create_sheet("Summary"); counts=Counter(r["status"] for r in reconciliation)
    billed=sum((r.get("billed_amount") or Decimal(0) for r in reconciliation),Decimal(0))
    matchedcalc=sum((r.get("calculated_amount") or Decimal(0) for r in reconciliation if r["status"] in ("Matched","Unmatched","Max Toll")),Decimal(0))
    mismatch_amount = sum((r.get("delta") or Decimal(0) for r in reconciliation if r["status"] in MISMATCH_STATUSES), Decimal(0))
    summary.append(["Metric","Value"])
    metrics={"Total invoice lines":len(reconciliation),"Total billed amount":billed,"Total calculated amount for matched comparisons":matchedcalc,
             "Matched count":counts["Matched"],"Matched percentage":(counts["Matched"]/len(reconciliation) if reconciliation else 0),
             "Mismatch count":sum(counts[status] for status in MISMATCH_STATUSES),"Mismatch amount":mismatch_amount,
             "Duplicate count":counts["Duplicate"],"Duplicate amount":sum((r["billed_amount"] or Decimal(0) for r in reconciliation if r["status"]=="Duplicate"),Decimal(0)),
             "Misread count":counts["Misread"],"Misread amount":sum((r["billed_amount"] or Decimal(0) for r in reconciliation if r["status"]=="Misread"),Decimal(0)),
             "Max Toll count":counts["Max Toll"],"Max Toll amount":sum((r["billed_amount"] or Decimal(0) for r in reconciliation if r["status"]=="Max Toll"),Decimal(0)),
             "Unmatched count":counts["Unmatched"],"Unmatched amount":sum((r["billed_amount"] or Decimal(0) for r in reconciliation if r["status"]=="Unmatched"),Decimal(0)),
             "Unassigned count":counts["Unassigned"],"Unassigned amount":sum((r["billed_amount"] or Decimal(0) for r in reconciliation if r["status"]=="Unassigned"),Decimal(0)),"No GPS count":counts["No GPS"],
             "Unbilled toll event count":len(unbilled),"Unbilled toll amount":sum((e.get("amount") or Decimal(0) for e in unbilled),Decimal(0))}
    for k,v in metrics.items():
        summary.append([k,v])
        if k == "Matched percentage":
            summary.cell(summary.max_row, 2).number_format = "0.0%"
    ue=wb.create_sheet("Unbilled Tolls"); ucols=sorted({k for row in unbilled for k in row if k!="raw"})
    if ucols: ue.append(ucols); [ue.append([r.get(k) for k in ucols]) for r in unbilled]
    dq=wb.create_sheet("Data Quality"); dq.append(["Issue Type","Count"])
    for k,v in quality.items(): dq.append([k,v])
    dq.append([]); qcols=sorted({k for row in run.get("quality_rows",[]) for k in row})
    if qcols: dq.append(qcols); [dq.append([r.get(k) for k in qcols]) for r in run["quality_rows"]]
    tw=wb.create_sheet("Trips"); tcols=["trip_id","vehicle_id","start","end","distance_km","vehicle_class","tollguru_type",
                                       "vehicle_type_source","pricing_status","calculated_cost","gps_points"]
    tw.append(tcols)
    for trip in trips:
        values = [trip.get(key) for key in tcols[:-1]]
        values.append(trip.get("gps_point_count", len(trip.get("gps_points") or [])))
        tw.append([value.to_decimal() if isinstance(value, Decimal128) else value for value in values])
    for sheet in wb.worksheets:
        sheet.freeze_panes="A2"; sheet.auto_filter.ref=sheet.dimensions
        for cell in sheet[1]: cell.font=Font(bold=True,color="FFFFFF"); cell.fill=PatternFill("solid",fgColor="244062")
        for column in sheet.columns:
            for cell in column:
                value = cell.value
                if isinstance(value, datetime) and value.utcoffset() is not None:
                    # Keep Excel date cells and preserve the instant in UTC.
                    cell.value = value.astimezone(timezone.utc).replace(tzinfo=None)
            letter=column[0].column_letter; width=min(55,max(12,max(len(str(c.value or "")) for c in column)+2)); sheet.column_dimensions[letter].width=width
    Path(path).parent.mkdir(parents=True,exist_ok=True); wb.save(path); return str(path)
