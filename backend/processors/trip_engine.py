#!/usr/bin/env python3
"""TollTally Day 2: GPS -> vehicle-specific journeys -> TollGuru CSVs.

No network calls unless --send is specified. MongoDB is read-only.
Uses only Python stdlib for processing and sending; pymongo for --mongo-uri.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_API_URL = (
    "https://3di52e4ncxkzhe4ojblouuwxgi0mhpgr.lambda-url.ap-south-1.on.aws/"
    "3001/gps-tracks-csv-upload-intermediate"
)

STOP_RADIUS_M = 75.0
MIN_STOP_MINUTES = 15.0
SHORT_BRIDGE_GAP = timedelta(minutes=30)
MAX_BRIDGE_GAP = timedelta(hours=24)
BRIDGE_RESUME_RADIUS_KM = 2.0

# Cruise speed km/h for estimating GPS silence, and fallback provider type.
CLASSES = {
    "car": (55.0, "2AxlesAuto"),
    "truck2": (65.0, "2AxlesTruck"),
    "truck3plus": (60.0, "3AxlesTruck"),
}

PROVIDER_SUFFIX = {
    "truck": "Truck", "auto": "Auto", "bus": "Bus", "motorcycle": "Motorcycle",
    "dualtire": "DualTire", "rv": "Rv", "ev": "EV",
}


@dataclass(frozen=True)
class Point:
    vehicle_id: str
    latitude: float
    longitude: float
    timestamp: datetime
    submicrosecond_ns: int = 0


@dataclass(frozen=True)
class Stop:
    kind: str
    start: datetime
    end: datetime
    minutes: float
    split_index: int
    gap_km: float = 0.0
    note: str = ""
    confidence: str = "observed_stationary_cluster"


def utc(value: Any, local_zone=timezone.utc) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) or re.fullmatch(r"-?\d{10,16}", str(value).strip()):
        epoch = float(value)
        dt = datetime.fromtimestamp(epoch / 1000 if abs(epoch) >= 100_000_000_000 else epoch, tz=timezone.utc)
    else:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_zone)
    return dt.astimezone(timezone.utc)


def record_time(record: dict) -> datetime:
    canonical = record.get("timestamp_exact") or record.get("timestamp_utc") or field(
        record, "timestamp_exact", "timestamp_utc"
    )
    if canonical is not None:
        return utc(canonical)
    value = record.get("timestamp") or field(record, "timestamp", "time", "recorded_at")
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc)
    if isinstance(value, str) and value.endswith(("Z", "+00:00")):
        return utc(value)
    zone = field(record, "time_zone", "timezone", "tz")
    if not zone:
        return utc(value)
    try:
        # Explicit offsets identify the instant even when an IANA zone is supplied.
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return utc(value)
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc)
    local = ZoneInfo(str(zone))
    valid = {utc(candidate) for fold in (0, 1)
             if (candidate := dt.replace(tzinfo=local, fold=fold)).astimezone(timezone.utc)
             .astimezone(local).replace(tzinfo=None) == dt}
    if len(valid) != 1:
        raise ValueError("Ambiguous or nonexistent local GPS time requires a UTC offset")
    return valid.pop()


def iso(dt: datetime) -> str:
    return utc(dt).isoformat(timespec="microseconds" if dt.microsecond else "seconds").replace("+00:00", "Z")


def point_time(point: Point) -> str:
    value = iso(point.timestamp)
    if point.submicrosecond_ns:
        if "." not in value:
            value = value[:-1] + ".000000Z"
        return f"{value[:-1]}{point.submicrosecond_ns:03d}Z"
    return value


def km(a: Point, b: Point) -> float:
    r = 6371.0088
    dlat = math.radians(b.latitude - a.latitude)
    dlon = math.radians(b.longitude - a.longitude)
    h = math.sin(dlat / 2) ** 2 + (
        math.cos(math.radians(a.latitude)) * math.cos(math.radians(b.latitude)) * math.sin(dlon / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(max(0.0, min(1.0, h))))


def field(record: dict, *names: str) -> Any:
    for name in names:
        value = record.get(name)
        if value is not None and str(value).strip():
            return value
    norm = {str(k).lower().replace("_", "").replace(" ", ""): v
            for k, v in record.items()}
    for name in names:
        value = norm.get(name.lower().replace("_", "").replace(" ", ""))
        if value is not None and str(value).strip():
            return value
    return None


def vehicle_class(config: dict) -> tuple[str, tuple[float, str]]:
    """Classify explicit vehicle type / axle count conservatively."""
    raw = str(field(config, "vehicle_type", "type", "vehicle_class", "class") or "").lower()
    compact = re.sub(r"[^a-z0-9]+", "", raw)
    axles_value = field(config, "axles", "axle_count", "number_of_axles")
    try:
        count = float(axles_value) if axles_value is not None else 0.0
        axles = int(count) if count.is_integer() else None
    except (ValueError, TypeError, OverflowError):
        axles = None
    explicit = re.fullmatch(r"([2-9])axles?(truck|auto|bus|motorcycle|dualtire|rv|ev)", compact)
    if any(x in compact for x in ("car", "cab", "sedan", "suv", "auto", "taxi", "pickup")):
        key = "car"
    elif axles is not None and axles >= 3:
        key = "truck3plus"
    elif any(x in compact for x in ("3axle", "4axle", "5axle", "6axle", "heavytruck", "tractortrailer", "semitruck")):
        key = "truck3plus"
    elif axles == 2 or "2axle" in compact or "truck" in compact or "lorry" in compact:
        key = "truck2"
    else:
        # Unknown types must not silently receive a car toll classification.
        raise ValueError(f"Unknown vehicle configuration: {config}. Supply type/axles in vehicles.csv")
    cruise, provider = CLASSES[key]
    if explicit:
        axle_count, kind = explicit.groups()
        provider = f"{axle_count}Axles{PROVIDER_SUFFIX[kind]}"
    elif provider.endswith("Truck") and axles is not None and 2 <= axles <= 9:
        provider = f"{axles}AxlesTruck"
    return key, (cruise, provider)


def return_glitch(start: Point, far: Point, last_far: Point, returned: Point, max_kmh: float) -> str | None:
    outward_hours = (far.timestamp - start.timestamp).total_seconds() / 3600
    return_hours = (returned.timestamp - last_far.timestamp).total_seconds() / 3600
    if not (outward_hours > 0 and 0 < return_hours <= 0.25):
        return None
    if km(last_far, returned) <= max_kmh * return_hours or km(start, returned) > 0.1:
        return None
    outward = km(start, far)
    if outward > max_kmh * outward_hours:
        return "isolated_spikes" if outward_hours <= 0.25 else None
    return "boomerangs" if outward >= 0.1 else None


def clean_points(raw: list[dict], vehicle_id: str, max_kmh: float = 160.0) -> tuple[list[Point], dict]:
    stats = Counter()
    parsed = []
    previous = None
    for item in raw:
        try:
            if str(field(item, "vehicle_id", "vehicleid") or vehicle_id) != vehicle_id:
                continue
            lat = float(field(item, "latitude", "lat"))
            lon = float(field(item, "longitude", "lon", "lng"))
            t = record_time(item)
            source = item.get("timestamp_exact") or item.get("timestamp_utc") or item.get("timestamp")
            fraction = re.search(r"\d{2}:\d{2}:\d{2}[.,]\d{6}(\d{1,3})", source) if isinstance(source, str) and "." in source[10:] else None
            submicrosecond_ns = int(fraction[1].ljust(3, "0")) if fraction else 0
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                stats["invalid_coordinates"] += 1
                continue
        except (ValueError, TypeError, OverflowError, OSError, ZoneInfoNotFoundError):
            stats["invalid_records"] += 1
            continue
        instant = (t, submicrosecond_ns)
        if previous is not None and instant < previous:
            stats["out_of_order_sorted"] += 1
        previous = instant
        parsed.append(Point(vehicle_id, lat, lon, t, submicrosecond_ns))

    parsed.sort(key=lambda point: (point.timestamp, point.submicrosecond_ns, point.latitude, point.longitude))
    clean = []
    previous = None
    for point in parsed:
        if point == previous:
            stats["exact_duplicates"] += 1
            continue
        if previous is not None and (point.timestamp, point.submicrosecond_ns) == (
            previous.timestamp, previous.submicrosecond_ns
        ):
            stats["same_time_conflicts"] += 1
        previous = point
        while len(clean) >= 2:
            a, b = clean[-2:]
            glitch = return_glitch(a, b, b, point, max_kmh)
            if glitch:
                stats[glitch] += 1
                clean.pop()
                continue
            # A second observation near the false turnaround can hide the
            # original outward leg from the three-point check.
            if (len(clean) >= 3 and b.timestamp - a.timestamp <= timedelta(minutes=15)
                    and km(a, b) <= 0.1
                    and return_glitch(clean[-3], a, b, point, max_kmh) == "boomerangs"):
                stats["boomerangs"] += 1
                del clean[-2:]
                continue
            break
        clean.append(point)
    return clean, dict(stats)


def detect_stops(points: list[Point], cruise_kmh: float, stop_radius_m: float = STOP_RADIUS_M,
                 silence_seconds: float = 180.0) -> tuple[list[Stop], list[dict]]:
    stops: list[Stop] = []
    warnings: list[dict] = []
    n = len(points)
    # Stationary clusters: an anchored point plus all subsequent points inside radius.
    i = 0
    while i < n - 1:
        j = i + 1
        while j < n and km(points[i], points[j]) * 1000 <= stop_radius_m:
            j += 1
        last = j - 1
        if last > i:
            mins = (points[last].timestamp - points[i].timestamp).total_seconds() / 60
            if mins >= 1:
                stops.append(Stop("stationary", points[i].timestamp,
                                  points[last].timestamp, mins, last + 1,
                                  note=f"Within {stop_radius_m:g} m of anchor"))
        # Advance to last cluster point, allowing next scan from that position.
        i = max(i+1, last)

    for idx in range(n-1):
        a, b = points[idx], points[idx+1]
        seconds = (b.timestamp - a.timestamp).total_seconds()
        dist = km(a, b)
        if seconds <= 0:
            continue
        implied_speed = dist / (seconds / 3600)
        confidence = ("discontinuous_gps_trace" if dist >= 5 and implied_speed > 160 else
                      "likely_stop" if dist * 1000 <= stop_radius_m else "ambiguous_gps_silence")
        if confidence == "discontinuous_gps_trace":
            stops.append(Stop("discontinuity", a.timestamp, b.timestamp, 0, idx + 1, dist,
                              "Straight-line speed exceeds 160 km/h", confidence))
        if seconds < silence_seconds:
            continue
        # conservative estimate of minimum stopped time (not a measured stop)
        estimated_stop_min = max(0.0, seconds / 60 - (dist / cruise_kmh) * 60)
        warnings.append({"type": "gps_gap", "start": iso(a.timestamp),
                         "end": iso(b.timestamp), "gap_minutes": round(seconds/60, 2),
                         "distance_km": round(dist, 3),
                         "confidence": confidence,
                         "estimated_stop_minutes": round(estimated_stop_min, 2),
                         "note": "Estimate assumes class cruise speed; distance is straight-line."})
        if estimated_stop_min >= 1:
            stops.append(Stop("silent_gap", a.timestamp, b.timestamp,
                              estimated_stop_min, idx+1, dist,
                              "Estimated parked time; may also be slow driving or a detour", confidence))
    return stops, warnings


def cleaned_distance_km(points: list[Point], min_step_m: float = 20.0) -> float:
    if not points:
        return 0.0
    total = 0.0
    anchor = points[0]
    for point in points[1:]:
        d = km(anchor, point)
        if d * 1000 >= min_step_m:
            total += d
            anchor = point
    return total


def load_protected(path: str | None) -> dict[str, list[tuple[datetime, datetime]]]:
    data = defaultdict(list)
    if not path:
        return data
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key = str(row["vehicle_id"]).strip()
            start, end = utc(row["start"]), utc(row["end"])
            if start > end:
                raise ValueError(f"Invalid protected interval for {key}")
            data[key].append((start, end))
    return data


def split_vehicle(points: list[Point], vehicle_id: str, config: dict,
                  protected: list[tuple[datetime, datetime]],
                  min_trip_km: float = 1.0, min_trip_points: int = 3,
                  recover_verified_ticket_segments: bool = False, *,
                  bridge_guard=None, length_stop_allowed=None) -> dict:
    # The legacy recovery flag remains accepted. Fragment recovery now applies to every trip.
    cls, (cruise, tollguru_type) = vehicle_class(config)
    stops, warnings = detect_stops(points, cruise)
    boundaries = {}
    length_stops = {}
    decisions = {}
    protected_indexes = set()
    for stop in stops:
        idx = stop.split_index
        if not 0 < idx < len(points):
            continue
        before, after = points[idx - 1].timestamp, points[idx].timestamp
        known_ticket = any(start <= after and before <= end for start, end in protected)
        if known_ticket:
            protected_indexes.add(idx)
            decisions[idx] = "known_ticket_interval"
            continue
        if stop.kind != "discontinuity":
            length_stops[idx] = stop
            if stop.minutes < MIN_STOP_MINUTES:
                continue
        previous = boundaries.get(idx)
        if previous is None or stop.kind == "discontinuity" or (
            previous.kind != "discontinuity" and stop.minutes > previous.minutes
        ):
            boundaries[idx] = stop

    cuts = []
    for idx in sorted(boundaries):
        nearby = cuts and idx - cuts[-1] <= 3 and (
            points[idx].timestamp - points[cuts[-1]].timestamp
        ).total_seconds() <= 120
        if nearby and boundaries[idx].kind != "discontinuity":
            decisions[idx] = "same_stop"
        else:
            cuts.append(idx)
            decisions[idx] = "split"

    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", vehicle_id)

    def info(start, end):
        section = points[start:end]
        first = section[0].timestamp
        start_time = point_time(section[0])
        digest = hashlib.sha256(f"{vehicle_id}|{start_time}".encode()).hexdigest()[:10]
        return {
            "trip_id": f"{safe_id}_{first.strftime('%Y%m%dT%H%M%SZ')}_{digest}",
            "vehicle_id": vehicle_id, "vehicle_class": cls, "tollguru_type": tollguru_type,
            "start": start_time, "end": point_time(section[-1]), "gps_points": len(section),
            "distance_km": round(cleaned_distance_km(section), 3),
            "boundary_before": asdict(boundaries.get(start) or length_stops[start])
            if start in boundaries or start in length_stops else None,
            "points": section,
        }

    def fragment_reason(start, end, minimum_points, minimum_km):
        if end - start < minimum_points:
            return "too_few_points"
        if cleaned_distance_km(points[start:end]) < minimum_km:
            return "under_minimum_movement"
        return None

    def summary(trip):
        return {key: value for key, value in trip.items() if key != "points"}

    edges = [0, *cuts, len(points)] if points else []
    sections = list(zip(edges, edges[1:]))
    recovered = []
    unpriceable = []
    absorbed = []
    pos = 0
    while pos < len(sections):
        start, end = sections[pos]
        reason = fragment_reason(start, end, min_trip_points, min_trip_km)
        if not reason:
            absorbed.append((start, end))
        else:
            record = dict(summary(info(start, end)), reason=reason)
            if absorbed and points[start].timestamp - points[absorbed[-1][1] - 1].timestamp <= timedelta(hours=6):
                prior, _ = absorbed[-1]
                absorbed[-1] = (prior, end)
                decisions[start] = "fragment_merged_previous"
                recovered.append(dict(record, decision=decisions[start]))
            elif pos + 1 < len(sections):
                _, following = sections[pos + 1]
                sections[pos + 1] = (start, following)
                decisions[end] = "fragment_merged_next"
                recovered.append(dict(record, decision=decisions[end]))
            elif not fragment_reason(start, end, 2, 0.1):
                absorbed.append((start, end))
                recovered.append(dict(record, decision="kept_short_trip"))
            else:
                unpriceable.append(dict(record, status="unpriceable",
                                        reason=fragment_reason(start, end, 2, 0.1)))
        pos += 1

    merged = []
    merged_boundaries = []
    confirmed_tickets = list(protected)
    bridge_calls = 0
    for start, end in absorbed:
        if merged:
            left, middle = merged[-1]
            before, after = points[middle - 1], points[start]
            gap = after.timestamp - before.timestamp
            if gap <= SHORT_BRIDGE_GAP or (
                gap <= MAX_BRIDGE_GAP and km(before, after) <= BRIDGE_RESUME_RADIUS_KM
            ):
                decision, calls, tickets = ("awaiting_pricing", 0, [])
                if bridge_guard is not None:
                    decision, calls, tickets = bridge_guard(info(left, middle), info(start, end))
                bridge_calls += calls
                decisions[start] = decision
                if decision == "ticket_bridge_merged":
                    merged_boundaries.append({
                        "at": iso(points[start].timestamp), "protected": True,
                        "kept_trip_id": info(left, middle)["trip_id"],
                        "superseded_trip_id": info(start, end)["trip_id"],
                        "tickets": [{"entry": iso(entry), "exit": iso(exit)} for entry, exit in tickets],
                    })
                    confirmed_tickets.extend(tickets)
                    protected_indexes.add(start)
                    merged[-1] = (left, end)
                    continue
            else:
                decisions[start] = "bridge_gap_over_24_hours" if gap > MAX_BRIDGE_GAP else "bridge_resume_too_far"
        merged.append((start, end))

    trips = []
    limit = timedelta(hours=24)
    length_indexes = sorted(
        idx for idx in length_stops
        if not any(start <= points[idx].timestamp and points[idx - 1].timestamp <= end
                   for start, end in confirmed_tickets)
    )
    for start, end in merged:
        while points[end - 1].timestamp - points[start].timestamp > limit:
            candidates = [
                idx for idx in length_indexes[bisect_right(length_indexes, start):bisect_right(length_indexes, end - 1)]
                if idx not in protected_indexes
                and (length_stop_allowed is None or length_stop_allowed(points[idx].timestamp))
                and idx - start >= 2 and end - idx >= 2
            ]
            before_limit = [idx for idx in candidates if points[idx - 1].timestamp - points[start].timestamp <= limit]
            after_limit = candidates[len(before_limit):]
            cut = next((idx for idx in [*reversed(before_limit), *after_limit]
                        if not fragment_reason(start, idx, 2, 0.1)
                        and not fragment_reason(idx, end, 2, 0.1)), None)
            if cut is None:
                break
            trip = info(start, cut)
            trips.append(trip)
            decisions[cut] = "length_split"
            start = cut
        trips.append(info(start, end))

    stop_times = [points[idx].timestamp for idx in length_indexes if idx not in protected_indexes]
    for trip in trips:
        first, last = trip["points"][0].timestamp, trip["points"][-1].timestamp
        trip["length_stops"] = [iso(time) for time in
                                stop_times[bisect_right(stop_times, first):bisect_right(stop_times, last)]]
        if last - first > limit:
            warnings.append({"type": "no_safe_stop_within_24_hours", "trip_id": trip["trip_id"]})
    boundary_decisions = [
        {"before": iso(points[idx - 1].timestamp), "after": iso(points[idx].timestamp),
         "protected": idx in protected_indexes, "decision": decision}
        for idx, decision in sorted(decisions.items())
    ]
    return {
        "vehicle_id": vehicle_id, "class": cls, "tollguru_type": tollguru_type,
        "threshold_minutes": MIN_STOP_MINUTES, "threshold_source": "fixed_stop_rule",
        "total_clean_points": len(points), "stop_count": len(stops),
        "protected_splits_avoided": len(protected_indexes),
        "stops": [asdict(stop) for stop in stops], "warnings": warnings, "trips": trips,
        "skipped": unpriceable, "unpriceable_fragments": unpriceable,
        "recovered_fragments": recovered, "merged_boundaries": merged_boundaries,
        "bridge_calls": bridge_calls, "boundary_decisions": boundary_decisions,
    }


def point_csv(points: list[Point]) -> str:
    f = io.StringIO(newline="")
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["latitude", "longitude", "timestamp"])
    for p in points:
        w.writerow([f"{p.latitude:.7f}", f"{p.longitude:.7f}", point_time(p)])
    return f.getvalue()


def csv_records(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def mongo_records(uri: str, db_name: str, vehicle_id: str, date: str | None):
    try:
        from pymongo import MongoClient
    except ImportError as e:
        raise SystemExit("Install pymongo: python -m pip install pymongo") from e
    client = MongoClient(uri, serverSelectionTimeoutMS=7000)
    db = client[db_name]
    f = {"vehicle_id": vehicle_id}
    # Filter in Python to support both BSON dates and ISO string timestamps.
    records = list(db.gps_points.find(f, {"_id": 0}).sort("timestamp", 1))
    vehicle = db.vehicles.find_one(f, {"_id": 0})
    client.close()
    if date:
        records = [r for r in records if record_time(r).date().isoformat() == date]
    return records, vehicle


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_tollguru(csv_body: str, vehicle_type: str, vehicle_name: str, url: str,
                  api_key: str) -> dict:
    endpoint = urlsplit(url)
    params = parse_qsl(endpoint.query, keep_blank_values=True)
    params.extend({"mapProvider": "osrm", "isAsync": "false",
                   "vehicle": json.dumps({"type": vehicle_type}), "vehicleName": vehicle_name}.items())
    endpoint = urlunsplit(endpoint._replace(query=urlencode(params)))
    request = Request(endpoint, data=csv_body.encode("utf-8"),
                      headers={"Content-Type": "text/csv", "x-api-key": api_key}, method="POST")
    try:
        response = build_opener(NoRedirect()).open(request, timeout=120)
    except HTTPError as error:
        response = error
    with response:
        status = response.status
        contents = response.read(12_000_001)
    if len(contents) > 12_000_000:
        return {"http_status": status, "ok": False, "response": {"body": "Response exceeds the cache size limit"}}
    try:
        data = json.loads(contents)
    except (ValueError, UnicodeError):
        data = {"body": contents[:2000].decode("utf-8", errors="replace")}
    return {"http_status": status, "ok": 200 <= status < 300, "response": data}


def request_hash(parts):
    digest = hashlib.sha256()
    for part in parts:
        data = part.encode()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def bridge_side(points, reverse=False):
    ordered = points[::-1] if reverse else points
    count, distance = 1, 0
    for before, after in zip(ordered, ordered[1:]):
        distance += km(before, after)
        if distance > 100 or abs(after.timestamp - ordered[0].timestamp) > timedelta(minutes=90):
            break
        count += 1
    return points[-count:] if reverse else points[:count]


def toll_events(response):
    if not response or not response.get("ok"):
        return None
    body = response.get("response")
    if not isinstance(body, dict) or str(body.get("status", "ok")).lower() != "ok":
        return None
    route = body.get("route")
    if not isinstance(route, dict):
        return None
    tolls = route.get("tolls")
    if tolls is None and route.get("hasTolls") is False:
        return []
    if not isinstance(tolls, list) or any(not isinstance(event, dict) for event in tolls):
        return None
    if isinstance(route.get("hasTolls"), bool) and route["hasTolls"] != bool(tolls):
        return None
    return tolls


def ticket(event):
    kind = str(field(event, "type", "tollType", "collectionType") or "").lower()
    return "ticket" in kind or "closed" in kind or any(
        isinstance(event.get(key), dict) for key in ("entry", "exit", "start", "end")
    )


def missing_id_from_pair(event):
    """Use the ordered plaza IDs when a ticket has no provider event ID."""
    if field(event, "id", "tollId") is not None:
        return None
    entry = event.get("entry") or event.get("start")
    exit = event.get("exit") or event.get("end")
    if isinstance(entry, dict) and isinstance(exit, dict):
        entry_id = field(entry, "id", "tollId", "plazaId")
        exit_id = field(exit, "id", "tollId", "plazaId")
        if entry_id is not None and exit_id is not None:
            return str(entry_id), str(exit_id)
    return None


def ticket_endpoint(event, points, entry):
    side = "entry" if entry else "exit"
    endpoint = event.get(side) or event.get("start" if entry else "end") or {}
    if not isinstance(endpoint, dict):
        return None
    arrival = endpoint.get("arrival")
    when = (field(endpoint, "timestamp_formatted", "timestamp", "time", "arrivalTime")
            or (arrival.get("time") if isinstance(arrival, dict) else None)
            or field(event, side + "Time", side + "Timestamp"))
    try:
        time = utc(when) if when is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    if time is not None and not points[0].timestamp <= time <= points[-1].timestamp:
        return None
    lat, lon = field(endpoint, "lat", "latitude"), field(endpoint, "lng", "lon", "longitude")
    place = endpoint.get("point")
    if isinstance(place, dict):
        geometry = place.get("geometry")
        coords = geometry.get("coordinates") if isinstance(geometry, dict) else None
        if isinstance(coords, list) and len(coords) >= 2:
            lon, lat = coords[:2]
    try:
        position = Point("", float(lat), float(lon), points[0].timestamp)
    except (ValueError, TypeError, OverflowError):
        position = None
    if time is None and position is None:
        return None
    candidates = []
    for point in points:
        distance = km(position, point) if position is not None else 0
        offset = abs((point.timestamp - time).total_seconds()) if time is not None else 0
        if distance <= 1 and offset <= 900:
            candidates.append((distance + offset / 60, point.timestamp))
    return min(candidates)[1] if candidates else None


def routing_failure(reply):
    if not isinstance(reply, dict) or reply.get("http_status") in (401, 403, 429):
        return False
    body = reply.get("response")
    if not isinstance(body, dict):
        return False
    error = body.get("error")
    details = error if isinstance(error, dict) else {}
    codes = (body.get("code"), details.get("code"), body.get("status"))
    if any(str(code).upper() == "ROUTING_ERROR" for code in codes):
        return True
    message = " ".join(str(value) for value in (
        error, body.get("message"), body.get("value"), body.get("body"), details.get("message"),
    )).lower()
    return reply.get("http_status") == 400 and bool(re.search(
        r"\brouting\b|\bno route\b|\bno matching route\b|\bmap[ -]matching\b", message
    ))


class TollGuruRun:
    def __init__(self, args, output, config):
        self.args = args
        self.output = output
        self.revision = field(config, "toll_config_revision")
        self.remaining = args.max_calls

    def cached(self, csv_body, vehicle_type, trip_id):
        inputs = [csv_body, vehicle_type, self.args.api_url, "osrm", "isAsync=false"]
        if self.revision:
            inputs.append(str(self.revision))
        key = request_hash(inputs)
        legacy = hashlib.sha256(("|".join(inputs[:4])).encode()).hexdigest()
        path = self.output / "provider-cache" / f"{key}.json"
        paths = [path, self.output / f"{trip_id}.response.json"]
        for candidate in paths:
            try:
                existing = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if toll_events(existing) is not None and (
                existing.get("request_hash") == key
                or (not self.revision and existing.get("request_hash") == legacy)
            ):
                return key, path, existing
        return key, path, None

    def price(self, csv_body, vehicle_type, trip_id):
        key, path, existing = self.cached(csv_body, vehicle_type, trip_id)
        if existing is not None:
            return existing, 0
        if not self.args.send or self.remaining == 0:
            return None, 0
        if self.remaining is not None:
            self.remaining -= 1
        try:
            response = send_tollguru(csv_body, vehicle_type, trip_id, self.args.api_url, self.args.api_key)
        except OSError:
            return None, 1
        response["request_hash"] = key
        if toll_events(response) is not None:
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(response, indent=2), encoding="utf-8")
        if response.get("http_status") in (401, 403, 429):
            self.remaining = 0
        return response, 1

    def price_trip(self, points, vehicle_type, trip_id, *, min_points=10, max_depth=6):
        if len(points) < 2:
            return None, 0
        key, cache_path, direct = self.cached(point_csv(points), vehicle_type, trip_id)
        if direct is not None:
            return direct, 0
        recovery_path = cache_path.with_name(f"{key}.recovery.json")
        try:
            recovery = json.loads(recovery_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            recovery = None
        if isinstance(recovery, dict) and recovery.get("request_hash") == key:
            return recovery, 0

        segments = []
        routed_ranges = []
        tolls = []
        calls = 0

        def visit(section, offset, depth):
            nonlocal calls
            csv_body = point_csv(section)
            part_key, part_path, reply = self.cached(csv_body, vehicle_type, trip_id)
            failure_path = part_path.with_name(f"{part_key}.routing-error.json")
            if reply is None:
                try:
                    reply = json.loads(failure_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                if not routing_failure(reply):
                    reply, attempts = self.price(csv_body, vehicle_type, trip_id)
                    calls += attempts
                    if routing_failure(reply):
                        failure_path.parent.mkdir(parents=True, exist_ok=True)
                        failure_path.write_text(json.dumps(reply, indent=2), encoding="utf-8")
            events = toll_events(reply)
            part = {
                "start": point_time(section[0]), "end": point_time(section[-1]),
                "start_index": offset, "end_index": offset + len(section) - 1,
                "points": len(section), "request_hash": part_key,
            }
            if events is not None:
                tolls.extend(events)
                if routed_ranges and routed_ranges[-1]["end_index"] == offset:
                    routed_ranges[-1].update(end=part["end"], end_index=part["end_index"])
                else:
                    routed_ranges.append({name: part[name] for name in ("start", "end", "start_index", "end_index")})
                segments.append(dict(part, status="routed",
                                     provider_costs=reply["response"]["route"].get("costs")))
            elif routing_failure(reply):
                if len(section) < max(4, min_points):
                    segments.append(dict(part, status="dropped", reason="routing_error_small_slice"))
                elif depth >= max_depth:
                    segments.append(dict(part, status="unresolved", reason="routing_error_depth_limit"))
                else:
                    mid = len(section) // 2
                    # Share the cut observation so neither side loses a connecting GPS edge.
                    visit(section[:mid], offset, depth + 1)
                    visit(section[mid - 1:], offset + mid - 1, depth + 1)
            else:
                reason = "provider_request_failed"
                if reply is None:
                    reason = "call_budget_exhausted" if self.remaining == 0 and self.args.send else "response_unavailable"
                segments.append(dict(part, status="unresolved", reason=reason))
            return reply

        original = visit(points, 0, 0)
        if not routing_failure(original):
            return original, calls

        # Keep each successful provider response in its own cache file. A partial
        # trace cannot establish a whole-route price or prove a ticket crossing.
        complete = all(part["status"] == "routed" for part in segments)
        recovery = {
            "request_hash": key, "http_status": original["http_status"], "ok": complete,
            "recovery": "recovered" if complete else "partial",
            "segments": segments, "routed_ranges": routed_ranges, "tolls": tolls,
        }
        if all(part["status"] != "unresolved" for part in segments):
            recovery_path.parent.mkdir(parents=True, exist_ok=True)
            recovery_path.write_text(json.dumps(recovery, indent=2), encoding="utf-8")
        return recovery, calls

    def boundary(self, a, b):
        def clear(trip, left):
            _, _, cached = self.cached(point_csv(trip["points"]), trip["tollguru_type"], trip["trip_id"])
            events = toll_events(cached)
            if not events:
                # A toll-free response does not identify either side of a ticket boundary.
                return False
            edge = events[-1] if left else events[0]
            return not ticket(edge) or (
                ticket_endpoint(edge, trip["points"], left) is not None
                and ticket_endpoint(edge, trip["points"], not left) is not None
            )

        left, right = bridge_side(a["points"], reverse=True), bridge_side(b["points"])
        bridge_csv = point_csv(left + right)
        gap = right[0].timestamp - left[-1].timestamp
        if gap <= SHORT_BRIDGE_GAP and clear(a, True) and clear(b, False):
            _, _, cached = self.cached(bridge_csv, a["tollguru_type"], a["trip_id"])
            if cached is None:
                return "prefilter_clear", 0, []
        reply, calls = self.price(bridge_csv, a["tollguru_type"], a["trip_id"])
        events = toll_events(reply)
        if events is None:
            return "bridge_deferred", calls, []
        intervals = []
        seen_pairs = set()
        for event in events:
            if not ticket(event):
                continue
            entry, exit = ticket_endpoint(event, left, True), ticket_endpoint(event, right, False)
            if entry is not None and exit is not None and entry < exit and (
                ticket_endpoint(event, right, True) is None and ticket_endpoint(event, left, False) is None
            ):
                pair_id = missing_id_from_pair(event)
                if pair_id is not None:
                    occurrence = (pair_id, entry, exit)
                    if occurrence in seen_pairs:
                        continue
                    seen_pairs.add(occurrence)
                intervals.append((entry, exit))
        return ("ticket_bridge_merged" if intervals else "no_crossing_ticket"), calls, intervals


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--gps-csv", help="GPS CSV file with vehicle_id,latitude,longitude,timestamp")
    src.add_argument("--mongo-uri", help="MongoDB URI (e.g. mongodb://localhost:27017)")
    ap.add_argument("--db", default="tolltally")
    ap.add_argument("--vehicles-csv", help="Vehicles configuration CSV; optional for Mongo source")
    ap.add_argument("--vehicle-id", required=True)
    ap.add_argument("--date", help="Optional UTC date YYYY-MM-DD")
    ap.add_argument("--protected-intervals", help="CSV vehicle_id,start,end (known ticket-road windows)")
    ap.add_argument("--output", default="results/day2_trips")
    ap.add_argument("--min-trip-km", type=float, default=1.0)
    ap.add_argument("--send", action="store_true", help="Actually send valid trips to TollGuru")
    ap.add_argument("--max-calls", type=int, help="Maximum combined bridge and trip requests")
    ap.add_argument("--api-url", default=os.getenv("TOLLGURU_API_URL", DEFAULT_API_URL))
    ap.add_argument("--api-key", default=os.getenv("TOLLGURU_API_KEY"))
    args = ap.parse_args()
    if args.min_trip_km < 0:
        ap.error("--min-trip-km must not be negative")
    if args.max_calls is not None and args.max_calls < 0:
        ap.error("--max-calls must not be negative")
    if args.date:
        datetime.strptime(args.date, "%Y-%m-%d")
    if args.send and not args.api_key:
        ap.error("--send needs TOLLGURU_API_KEY environment variable or --api-key")

    config = None
    if args.mongo_uri:
        raw, config = mongo_records(args.mongo_uri, args.db, args.vehicle_id, None)
    else:
        raw = csv_records(Path(args.gps_csv))
    if args.vehicles_csv:
        configs = csv_records(Path(args.vehicles_csv))
        config = next((r for r in configs if str(field(r, "vehicle_id", "vehicleid")) == args.vehicle_id), None)
    if not config:
        ap.error("Vehicle configuration missing. Provide --vehicles-csv or a MongoDB vehicles record")

    points, cleaning = clean_points(raw, args.vehicle_id)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    pricing = TollGuruRun(args, out, config)

    def in_scope(trip):
        return not args.date or trip["start"][:10] <= args.date <= trip["end"][:10]

    def guard(left, right):
        if in_scope(left) or in_scope(right):
            return pricing.boundary(left, right)
        return "outside_report_date", 0, []

    result = split_vehicle(points, args.vehicle_id, config,
                           load_protected(args.protected_intervals).get(args.vehicle_id, []),
                           min_trip_km=args.min_trip_km, bridge_guard=guard)
    manifest = {"vehicle_id": args.vehicle_id, "cleaning": cleaning,
                "class": result["class"], "tollguru_type": result["tollguru_type"],
                "threshold_minutes": result["threshold_minutes"],
                "threshold_source": result["threshold_source"],
                "stop_count": result["stop_count"],
                "protected_splits_avoided": result["protected_splits_avoided"],
                "warnings": result["warnings"], "trips": [], "skipped": []}
    manifest.update({key: result[key] for key in (
        "merged_boundaries", "recovered_fragments", "unpriceable_fragments",
        "bridge_calls", "boundary_decisions",
    )})
    for skipped in result["skipped"]:
        manifest["skipped"].append({k: v for k, v in skipped.items() if k != "points"})
    for trip in result["trips"]:
        if not in_scope(trip):
            continue
        body = point_csv(trip["points"])
        csv_file = out / f"{trip['trip_id']}.csv"
        csv_file.write_text(body, encoding="utf-8")
        metadata = {k: v for k, v in trip.items() if k != "points"}
        metadata["csv_file"] = str(csv_file)
        response, calls = pricing.price_trip(trip["points"], trip["tollguru_type"], trip["trip_id"])
        if response is not None:
            response_file = out / f"{trip['trip_id']}.response.json"
            response_file.write_text(json.dumps(response, indent=2), encoding="utf-8")
            metadata["tollguru"] = {"cached": calls == 0, "http_status": response["http_status"],
                                   "ok": response["ok"], "api_calls": calls}
            if "recovery" in response:
                metadata["tollguru"].update(
                    status=response["recovery"], segments=response["segments"],
                    routed_ranges=response["routed_ranges"],
                )
        elif args.send:
            metadata["tollguru"] = {"status": "deferred"}
        manifest["trips"].append(metadata)
    manifest_file = out / f"{re.sub(r'[^A-Za-z0-9_-]', '_', args.vehicle_id)}_manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"vehicle_id": args.vehicle_id, "class": result["class"],
                      "threshold_minutes": result["threshold_minutes"],
                      "threshold_source": result["threshold_source"],
                      "trips": len(manifest["trips"]), "skipped": len(manifest["skipped"]),
                      "manifest": str(manifest_file)}, indent=2))


if __name__ == "__main__":
    main()
