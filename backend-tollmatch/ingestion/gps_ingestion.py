from datetime import datetime, timezone
import hashlib
import json
import pandas as pd
from zoneinfo import ZoneInfo
from ingestion.identifiers import identifier

ALIASES = {"unit": ("unit", "unit_id", "vehicle_id", "vehicle", "transponder_id"),
           "latitude": ("latitude", "lat"), "longitude": ("longitude", "lon", "lng"),
           "gps_timestamp": ("gps_timestamp", "timestamp", "time", "recorded_at")}
MOTION_FIELDS = ("speed_mph", "speed_kmh", "speed_kph", "ignition_on", "ignition", "engine_on", "engine_status")

def _parse_timestamp(rawtime, local_timezone=None):
    if rawtime is None:
        return None
    try:
        if isinstance(rawtime, datetime):
            dt = rawtime
        elif isinstance(rawtime, str):
            text = rawtime.strip()
            if not text:
                return None
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                dt = pd.Timestamp(rawtime).to_pydatetime()
        else:
            dt = pd.Timestamp(rawtime).to_pydatetime()
        if pd.isna(dt):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc)
    if not local_timezone:
        raise ValueError("Naive GPS timestamp requires --gps-timezone or a per-record time_zone/timezone field")
    try:
        zone = ZoneInfo(str(local_timezone))
    except KeyError as exc:
        raise ValueError(f"Unknown GPS timezone: {local_timezone!r}") from exc
    valid = {candidate.astimezone(timezone.utc) for fold in (0, 1)
             if (candidate := dt.replace(tzinfo=zone, fold=fold)).astimezone(zone).replace(tzinfo=None) == dt}
    if len(valid) != 1:
        raise ValueError("Ambiguous or nonexistent local GPS timestamp requires an explicit UTC offset")
    return valid.pop()

def _resolve_field(row, aliases):
    for key in aliases:
        if key in row:
            return row.get(key)
    lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items()}
    for key in aliases:
        if key in lowered:
            return lowered[key]
    return None

def _timezone_for(row, default_timezone):
    value = _resolve_field(row, ("time_zone", "timezone", "tz"))
    if value is None or pd.isna(value):
        return default_timezone
    value = str(value).strip()
    return value if value and value.casefold() not in {"nan", "nat", "none"} else default_timezone

def normalize_gps_batches(batches, unit_id, quality, field_map=None, now=None, start=None, end=None,
                          default_timezone=None):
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
            unit = identifier(raw_unit) or identifier(unit_id)
            rawtime = doc.get(ts_key) if ts_key else _resolve_field(doc, ALIASES["gps_timestamp"])
            local_timezone = _timezone_for(doc, default_timezone)
            raw_lat = doc.get(lat_key) if lat_key else _resolve_field(doc, ALIASES["latitude"])
            raw_lon = doc.get(lon_key) if lon_key else _resolve_field(doc, ALIASES["longitude"])
            timestamp_error = None
            try:
                dt = _parse_timestamp(rawtime, local_timezone)
            except ValueError as exc:
                dt = None
                timestamp_error = str(exc)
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
                quality.add("invalid_timestamp", rid, unit,
                            timestamp_error or f"Unparseable timestamp: {rawtime!r}", "excluded")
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
                    point = {"vehicle_id": unit, "latitude": lat, "longitude": lon, "timestamp": dt.isoformat()}
                    for key in MOTION_FIELDS:
                        value = doc.get((field_map or {}).get(key, key))
                        if value is not None:
                            point[key] = value
                    points.append(point)
    points.sort(key=lambda r: r["timestamp"])
    return points, {"received": received, "valid": len(points), "invalid": invalid, "duplicates": duplicates}

def load_gps(path, quality, now=None, start=None, end=None, default_timezone=None):
    frame = pd.read_parquet(path)
    return load_gps_records(frame.to_dict("records"), quality, now, start, end,
                            source_schema=str(frame.dtypes.to_dict()), default_timezone=default_timezone)

def load_gps_records(records, quality, now=None, start=None, end=None, source_schema="MongoDB documents",
                     default_timezone=None):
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
        unit = None if pd.isna(unit) else identifier(unit)
        rawtime = row.get("gps_timestamp")
        local_timezone = _timezone_for(row, default_timezone)
        timestamp_error = None
        try:
            dt = _parse_timestamp(rawtime, local_timezone)
        except ValueError as exc:
            dt = None
            timestamp_error = str(exc)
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
            quality.add("invalid_timestamp", rid, unit,
                        timestamp_error or f"Unparseable timestamp: {rawtime!r}", "excluded")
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
            norm.update({key: row[key] for key in MOTION_FIELDS if key in row and not pd.isna(row[key])})
            grouped.setdefault(unit, []).append(norm)
    for unit in grouped: grouped[unit].sort(key=lambda r: r["timestamp"])
    return rows, grouped, {"source_schema": source_schema, "records_received": len(rows),
                           "valid_records": sum(map(len, grouped.values())), "units": len(grouped)}
