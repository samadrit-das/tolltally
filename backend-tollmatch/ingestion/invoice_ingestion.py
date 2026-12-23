import csv, hashlib, json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd

def load_invoice_timezones(path):
    rules = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        "default": ZoneInfo(rules["default"]) if rules.get("default") else None,
        "agencies": {agency.casefold(): ZoneInfo(zone) for agency, zone in rules.get("agencies", {}).items()},
        "plazas": {
            agency.casefold(): {plaza.casefold(): ZoneInfo(zone) for plaza, zone in plazas.items()}
            for agency, plazas in rules.get("plazas", {}).items()
        },
        "reinterpret_utc": rules.get("reinterpret_utc") is True,
    }

def invoice_timestamp(value, agency, plaza, rules):
    if not value:
        return None
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        return None
    if rules and (stamp.tzinfo is None or (rules["reinterpret_utc"] and stamp.utcoffset().total_seconds() == 0)):
        agency_key = str(agency or "").strip().casefold()
        plaza_key = str(plaza or "").strip().casefold()
        zone = rules["plazas"].get(agency_key, {}).get(plaza_key) or rules["agencies"].get(agency_key) or rules["default"]
        if zone is None:
            raise ValueError(f"No invoice timezone configured for agency {agency!r}, plaza {plaza!r}")
        stamp = stamp.tz_localize(None).tz_localize(zone, ambiguous="raise", nonexistent="raise")
    return (stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")).to_pydatetime()

def load_invoices(path, quality, timezones=None):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        rows = list(reader)
    return load_invoice_records(rows,quality,headers,timezones=timezones)

def load_invoice_records(rows,quality,headers=None,index_offset=0,timezones=None):
    headers=(headers or list(rows[0].keys())) if rows else (headers or [])
    norm_headers={str(h).strip().lower().replace(" ","_").replace("-","_"):h for h in headers}
    compact={key.replace("_",""):source for key,source in norm_headers.items()}
    def val(row,*names):
        h=next((norm_headers[n] for n in names if n in norm_headers),None)
        if h is None: h=next((compact[n.replace("_","")] for n in names if n.replace("_","") in compact),None)
        return row.get(h) if h else None
    result = []
    for local_i, raw in enumerate(rows):
        i = index_offset + local_i
        raw=dict(raw)
        source_mongo_id=raw.pop("_id",None)
        tx = val(raw, "transaction_id", "transactionid", "trans_id", "transid", "txn_id")
        unit, tag = val(raw, "unit", "unit_id", "vehicle_id", "vehicleid"), val(raw, "tag_no", "tagno", "tag_number", "tag", "tag/plate_id")
        agency = val(raw, "agency")
        entry_plaza = val(raw, "entry_plaza", "toll_loc_name_start", "entry")
        exit_plaza = val(raw, "exit_plaza", "toll_loc_name_end", "exit")
        tollraw = val(raw, "toll_datetime", "toll_timestamp", "transaction_time", "toll_date_time")
        source_time = val(raw, "source_toll_timestamp")
        if timezones and source_time:
            tollraw = source_time
        if not tollraw:
            toll_date=val(raw,"toll_date","transaction_date")
            clock=val(raw,"exit_time") or val(raw,"entry_time")
            if toll_date and clock and str(clock).strip()[0:10].count("-") != 2:
                tollraw=f"{str(toll_date).strip()} {str(clock).strip()}"
            else: tollraw=clock or toll_date
        postraw = val(raw, "post_date", "posting_date")
        toll_error = None
        try:
            toll = invoice_timestamp(tollraw, agency, exit_plaza if exit_plaza not in (None, "", "-") else entry_plaza, timezones)
        except Exception as exc:
            toll = None
            toll_error = str(exc)
        try: posting = invoice_timestamp(postraw, None, None, None)
        except Exception: posting = None
        amountraw = val(raw, "amount", "billed_amount", "cost", "tolls_paid")
        try:
            amount_text = str(amountraw).replace("$", "").replace(",", "").strip() if amountraw is not None else ""
            amount = Decimal(amount_text) if amount_text else None
        except InvalidOperation: amount = None
        rid = hashlib.sha256(f"{i}|{json.dumps(raw, sort_keys=True,default=str)}".encode()).hexdigest()
        row = {"record_id": rid, "source_index": i, "transaction_id": tx or f"row-{i+1}",
               "source_mongo_id":str(source_mongo_id) if source_mongo_id is not None else None,
               "unit": str(unit).strip() if unit else None, "tag_no": str(tag).strip() if tag else None,
               "agency": agency, "toll_timestamp": toll, "posting_date": posting,
               "source_toll_timestamp": source_time or (str(tollraw) if tollraw else None),
               "amount": amount, "entry_plaza": entry_plaza, "exit_plaza": exit_plaza,
               "toll_class": val(raw, "toll_class", "tollclass", "class"), "raw": raw}
        if not toll: quality.add("missing_toll_timestamp", rid, row["unit"], toll_error or "No usable toll transaction time", "retained_unmatched")
        if amount is None: quality.add("invalid_invoice_amount", rid, row["unit"], f"Invalid amount: {amountraw!r}", "retained_unmatched")
        result.append(row)
    return result, {"source_headers": headers, "records_received": len(result), "invalid_rows": sum(x["amount"] is None or x["toll_timestamp"] is None for x in result)}
