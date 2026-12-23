from datetime import datetime, timezone
import hashlib
import json
import pandas as pd

ALIASES = {"unit": ("unit", "unit_id", "vehicle_id", "vehicle"),
           "latitude": ("latitude", "lat"), "longitude": ("longitude", "lon", "lng"),
           "gps_timestamp": ("gps_timestamp", "timestamp", "time", "recorded_at")}

def _parse_timestamp(rawtime):
    if rawtime is None:
        return None
    if isinstance(rawtime, datetime):
        return rawtime.replace(tzinfo=timezone.utc) if rawtime.tzinfo is None else rawtime.astimezone(timezone.utc)
    if isinstance(rawtime, str):
        text = rawtime.strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            pass
    try:
        stamp = pd.Timestamp(rawtime)
        if pd.isna(stamp):
            return None
        stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
        return stamp.to_pydatetime()
    except Exception:
        return None

def _resolve_field(row, aliases):
    for key in aliases:
        if key in row:
            return row.get(key)
    lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items()}
    for key in aliases:
        if key in lowered:
            return lowered[key]
    return None

def normalize_gps_batches(batches, unit_id, quality, field_map=None, now=None, start=None, end=None):
    """Stream-normalize one vehicle's GPS records without loading a full DataFrame."""
    now = now or datetime.now(timezone.utc)
    unit_key = field_map.get("unit") if field_map else None
    lat_key = field_map.get("latitude") if field_map else None
    lon_key = field_map.get("longitude") if field_map else None
    ts_key = field_map.get("gps_timestamp") if field_map else None
    points = []
    seen = set()
    received = 0
    invalid = 0
    duplicates = 0
    for batch in batches:
        for doc in batch:
            received += 1
            raw_unit = doc.get(unit_key) if unit_key else _resolve_field(doc, ALIASES["unit"])
            unit = None if raw_unit is None or (raw_unit != raw_unit) else str(raw_unit).strip()
            if not unit:
                unit = str(unit_id).strip() if unit_id is not None else None
            rawtime = doc.get(ts_key) if ts_key else _resolve_field(doc, ALIASES["gps_timestamp"])
            raw_lat = doc.get(lat_key) if lat_key else _resolve_field(doc, ALIASES["latitude"])
            raw_lon = doc.get(lon_key) if lon_key else _resolve_field(doc, ALIASES["longitude"])
            dt = _parse_timestamp(rawtime)
            try:
                lat, lon = float(raw_lat), float(raw_lon)
                validcoord = -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0)
            except (ValueError, TypeError):
                lat = lon = None
                validcoord = False
            rid = str(doc.get("_id")) if doc.get("_id") is not None else f"{unit}:{received}"
            if not unit:
                quality.add("missing_unit", rid, None, "GPS record has no unit ID", "retained")
            if dt is None:
                invalid += 1
                quality.add("invalid_timestamp", rid, unit, f"Unparseable timestamp: {rawtime!r}", "excluded")
            elif dt > now:
                invalid += 1
                quality.add("future_timestamp", rid, unit, "GPS timestamp is after processing time", "excluded")
            if not validcoord:
                invalid += 1
                quality.add("invalid_coordinates", rid, unit, f"Invalid or zero coordinates: {lat}, {lon}", "excluded")
            if unit and dt and validcoord:
                key = (dt, lat, lon)
                if key in seen:
                    duplicates += 1
                    quality.add("duplicate_gps", rid, unit, "Exact duplicate GPS record", "retained_raw_excluded_processing")
                    continue
                seen.add(key)
                if dt <= now and (start is None or dt >= start) and (end is None or dt < end):
                    points.append({"vehicle_id": unit, "latitude": lat, "longitude": lon, "timestamp": dt.isoformat()})
    points.sort(key=lambda r: r["timestamp"])
    return points, {"received": received, "valid": len(points), "invalid": invalid, "duplicates": duplicates}

def load_gps(path, quality, now=None, start=None, end=None):
    frame = pd.read_parquet(path)
    return load_gps_records(frame.to_dict("records"),quality,now,start,end,source_schema=str(frame.dtypes.to_dict()))

def load_gps_records(records, quality, now=None, start=None, end=None, source_schema="MongoDB documents"):
    frame=pd.DataFrame.from_records(records)
    frame.columns = [str(c).strip().lower().replace(" ", "_") for c in frame.columns]
    for canonical, names in ALIASES.items():
        found = next((name for name in names if name in frame.columns), None)
        if found and found != canonical:
            frame = frame.rename(columns={found: canonical})
    missing = set(ALIASES) - set(frame.columns)
    if missing:
        raise ValueError(f"GPS Parquet missing required columns {sorted(missing)}; found {list(frame.columns)}")
    now = now or datetime.now(timezone.utc)
    rows, grouped, seen = [], {}, set()
    for index, original in enumerate(frame.to_dict("records")):
        row = dict(original)
        source_mongo_id=row.pop("_id",None)
        unit = row.get("unit")
        unit = None if pd.isna(unit) else str(unit).strip()
        rawtime = row.get("gps_timestamp")
        try:
            stamp = pd.Timestamp(rawtime)
            stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
            dt = stamp.to_pydatetime()
        except Exception:
            dt = None
        try:
            lat, lon = float(row["latitude"]), float(row["longitude"])
            validcoord = -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0)
        except (ValueError, TypeError):
            lat = lon = None; validcoord = False
        rid = hashlib.sha256(json.dumps([index, row], sort_keys=True, default=str).encode()).hexdigest()
        row.update({"_source_index": index, "_record_id": rid, "unit": unit,
                    "gps_timestamp_utc": dt.isoformat() if dt else None,
                    "source_mongo_id":str(source_mongo_id) if source_mongo_id is not None else None})
        rows.append(row)
        if not unit:
            quality.add("missing_unit", rid, None, "GPS record has no unit ID", "retained")
        if dt is None:
            quality.add("invalid_timestamp", rid, unit, f"Unparseable timestamp: {rawtime!r}", "excluded")
        elif dt > now:
            quality.add("future_timestamp", rid, unit, "GPS timestamp is after processing time", "excluded")
        if not validcoord:
            quality.add("invalid_coordinates", rid, unit, f"Invalid or zero coordinates: {lat}, {lon}", "excluded")
        key = (unit, dt, lat, lon)
        duplicate = key in seen
        if duplicate: quality.add("duplicate_gps", rid, unit, "Exact duplicate GPS record", "retained_raw_excluded_processing")
        seen.add(key)
        inrange = (start is None or dt is not None and dt >= start) and (end is None or dt is not None and dt < end)
        if unit and dt and dt <= now and validcoord and not duplicate and inrange:
            norm = {"vehicle_id": unit, "latitude": lat, "longitude": lon, "timestamp": dt.isoformat()}
            grouped.setdefault(unit, []).append(norm)
    for unit in grouped: grouped[unit].sort(key=lambda r: r["timestamp"])
    return rows, grouped, {"source_schema": source_schema, "records_received": len(rows),
                           "valid_records": sum(map(len, grouped.values())), "units": len(grouped)}
