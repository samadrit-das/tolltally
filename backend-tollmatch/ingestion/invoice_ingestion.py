import csv, hashlib, json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd
from ingestion.identifiers import identifier

def with_invoice_date(clock, toll_date):
    if isinstance(clock, str) and re.match(r"^\s*\d{1,2}:\d{2}", clock):
        return f"{toll_date} {clock.strip()}" if toll_date else None
    return clock

def load_invoice_timezones(path):
    rules = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        "default": ZoneInfo(rules["default"]) if rules.get("default") else None,
        "agencies": {agency.strip().casefold(): ZoneInfo(zone) for agency, zone in rules.get("agencies", {}).items()},
        "plazas": {
            agency.strip().casefold(): {plaza.strip().casefold(): ZoneInfo(zone) for plaza, zone in plazas.items()}
            for agency, plazas in rules.get("plazas", {}).items()
        },
        "reinterpret_utc": rules.get("reinterpret_utc") is True,
    }

def invoice_timezone(agency, plaza, rules):
    if not rules:
        return None
    agency_key = str(agency or "").strip().casefold()
    plaza_key = str(plaza or "").strip().casefold()
    return rules["plazas"].get(agency_key, {}).get(plaza_key) or rules["agencies"].get(agency_key) or rules["default"]

def invoice_timestamp(value, agency, plaza, rules, *, require_timezone=False):
    if not value:
        return None
    if require_timezone and isinstance(value, str) and (
        len(value.strip()) <= 10 or re.match(r"^\s*\d{1,2}:\d{2}", value)
    ):
        raise ValueError("Invoice transaction time requires a date and clock time")
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        return None
    if rules and (stamp.tzinfo is None or (rules["reinterpret_utc"] and stamp.utcoffset().total_seconds() == 0)):
        zone = invoice_timezone(agency, plaza, rules)
        if zone is None:
            raise ValueError(f"No invoice timezone configured for agency {agency!r}, plaza {plaza!r}")
        stamp = stamp.tz_localize(None).tz_localize(zone, ambiguous="raise", nonexistent="raise")
    if require_timezone and stamp.tzinfo is None:
        raise ValueError("Local invoice timestamp requires a named timezone profile")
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
        fields = [norm_headers.get(name) for name in names] + [compact.get(name.replace("_", "")) for name in names]
        return next((row[field] for field in fields
                     if field is not None and field in row and row[field] not in (None, "")), None)
    result = []
    for local_i, raw in enumerate(rows):
        i = index_offset + local_i
        raw=dict(raw)
        source_mongo_id=raw.pop("_id",None)
        original = raw
        while isinstance(original.get("raw"), dict):
            original = original["raw"]
        source_fields = {str(key).strip().lower().replace(" ", "_").replace("-", "_"): value
                         for key, value in original.items()}
        tx = val(raw, "transaction_id", "transactionid", "trans_id", "transid", "txn_id")
        unit, tag = val(raw, "unit", "unit_id", "vehicle_id", "vehicleid"), val(raw, "tag_no", "tagno", "tag_number", "tag", "tag/plate_id")
        unit, tag = identifier(unit), identifier(tag)
        cost_center_fields = ("cost_center", "cost_center_id", "costcenter", "costcenterid")
        cost_center = val(raw, *cost_center_fields)
        if cost_center is None:
            cost_center = next((source_fields[field] for field in cost_center_fields
                                if source_fields.get(field) not in (None, "")), None)
        agency = val(raw, "agency")
        entry_plaza = identifier(val(raw, "entry_plaza", "toll_loc_name_start", "entry"))
        exit_plaza = identifier(val(raw, "exit_plaza", "toll_loc_name_end", "exit"))
        tollraw = val(raw, "toll_datetime", "toll_timestamp", "transaction_time", "toll_date_time")
        source_time = val(raw, "source_toll_timestamp")
        original_clock = (source_fields.get("toll_datetime") or source_fields.get("toll_timestamp")
                          or source_fields.get("transaction_time"))
        if not original_clock:
            original_clock = with_invoice_date(source_fields.get("exit_time") or source_fields.get("entry_time"),
                                               source_fields.get("toll_date") or source_fields.get("transaction_date"))
        source_time = source_time or (original_clock if original is not raw else None)
        if timezones and source_time:
            tollraw = source_time
        if not tollraw:
            toll_date=val(raw,"toll_date","transaction_date")
            clock=val(raw,"exit_time") or val(raw,"entry_time")
            tollraw = with_invoice_date(clock, toll_date)
        postraw = val(raw, "post_date", "posting_date")
        toll_plaza = exit_plaza if exit_plaza not in (None, "", "-") else entry_plaza
        toll_zone = invoice_timezone(agency, toll_plaza, timezones)
        toll_error = None
        try:
            toll = invoice_timestamp(tollraw, agency, toll_plaza, timezones, require_timezone=True)
        except Exception as exc:
            toll = None
            toll_error = str(exc)
        try: posting = invoice_timestamp(postraw, None, None, None)
        except Exception: posting = None
        entry_stamp = None
        invalid_entry_time = False
        entry_clock = source_fields.get("entry_time")
        if entry_clock and source_fields.get("exit_time"):
            source_date = source_fields.get("toll_date") or source_fields.get("transaction_date")
            entry_clock = with_invoice_date(entry_clock, source_date)
            try:
                entry_stamp = invoice_timestamp(entry_clock, agency, entry_plaza, timezones, require_timezone=True)
                if entry_stamp is None:
                    raise ValueError("Invoice entry time requires a date and clock time")
            except Exception as exc:
                invalid_entry_time = True
                quality.add("invalid_invoice_entry_time", f"invoice-{i+1}", unit, str(exc), "retained_unmatched")
        amountraw = val(raw, "amount", "billed_amount", "cost", "tolls_paid")
        try:
            amount_text = str(amountraw).replace("$", "").replace(",", "").strip() if amountraw is not None else ""
            amount = Decimal(amount_text) if amount_text else None
            if amount is not None and not amount.is_finite():
                amount = None
        except InvalidOperation: amount = None
        rid = hashlib.sha256(f"{i}|{json.dumps(raw, sort_keys=True,default=str)}".encode()).hexdigest()
        row = {"record_id": rid, "source_index": i, "transaction_id": identifier(tx),
               "source_mongo_id":str(source_mongo_id) if source_mongo_id is not None else None,
               "unit": unit, "tag_no": tag, "cost_center": identifier(cost_center),
               "agency": agency, "toll_timestamp": toll, "posting_date": posting,
               "toll_timezone": toll_zone.key if toll_zone else identifier(val(raw, "toll_timezone")),
               "source_toll_timestamp": source_time or (str(tollraw) if tollraw else None),
               "amount": amount, "entry_plaza": entry_plaza, "exit_plaza": exit_plaza,
               "toll_entry_timestamp": entry_stamp,
               "invalid_entry_time": invalid_entry_time,
               "toll_class": val(raw, "toll_class", "tollclass", "class"), "raw": original}
        row["entry_location_name"] = identifier(source_fields.get("toll_loc_name_start"))
        row["exit_location_name"] = identifier(source_fields.get("toll_loc_name_end"))
        for side in ("entry", "exit"):
            fields = (f"{side}_direction", "direction", "travel_direction")
            row[f"{side}_direction"] = identifier(val(raw, *fields) or next(
                (source_fields[field] for field in fields if source_fields.get(field)), None))
        method = (val(raw, "invoice_payment_method", "payment_method", "charge_type", "read_type", "detection_method", "transactiondesc")
                  or next((source_fields[key] for key in ("invoice_payment_method", "payment_method", "charge_type",
                                                         "read_type", "detection_method", "transactiondesc")
                           if source_fields.get(key)), None))
        method = " ".join(str(method or "").casefold().replace("-", " ").replace("_", " ").split())
        row["invoice_payment_method"] = (
            "tag" if method in {"tag", "transponder", "tag read", "transponder read", "electronic tag", "tolltag", "ez tag", "ez pass"}
            else "plate" if method in {"plate", "license plate", "plate read", "pay by plate", "toll by plate", "video", "zipcash"}
            else None)
        row["billing_method_assumed"] = row["invoice_payment_method"] is None
        if not toll: quality.add("missing_toll_timestamp", rid, row["unit"], toll_error or "No usable toll transaction time", "retained_unmatched")
        if amount is None: quality.add("invalid_invoice_amount", rid, row["unit"], f"Invalid amount: {amountraw!r}", "retained_unmatched")
        result.append(row)
    return result, {"source_headers": headers, "records_received": len(result), "invalid_rows": sum(x["amount"] is None or x["toll_timestamp"] is None for x in result)}
