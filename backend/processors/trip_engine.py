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
from dataclasses import asdict, dataclass, field as dataclass_field, replace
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

STOP_RADIUS_M = 250.0
MIN_STOP_MINUTES = 15.0
FACILITY_STOP_MINUTES = 45.0
DEPOT_STOP_MINUTES = 30.0
OVERNIGHT_MINUTES = 8 * 60
REPORTING_GAP_SECONDS = 15 * 60
MAX_STAY_SAMPLE_GAP_SECONDS = 45 * 60
MAX_CORRIDOR_GAP_SECONDS = 8 * 3600
LOW_SPEED_KMH = 4.0
MIN_TRIP_KM = 1.0
SHORT_BRIDGE_GAP = timedelta(minutes=30)
MAX_BRIDGE_GAP = timedelta(hours=24)
BRIDGE_RESUME_RADIUS_KM = 2.0
MAX_YARD_TRANSFER_MINUTES = 5.0
MAX_YARD_TRANSFER_METERS = 500.0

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
    speed_kmh: float | None = dataclass_field(default=None, compare=False)
    ignition_on: bool | None = dataclass_field(default=None, compare=False)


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
    facility_id: str | None = None
    classification: str = "mid_trip"
    first_index: int = 0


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
    zone = field(record, "time_zone", "timezone", "tz")
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return utc(value)
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc)
    if not zone:
        raise ValueError("Naive GPS timestamp requires a UTC offset or time_zone/timezone field")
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


def fleet_axle_class(config: dict) -> str | None:
    """Return a supported class only when the fleet record gives an exact axle count."""
    value = field(config, "axles", "axle_count", "number_of_axles")
    if value is not None:
        try:
            axles = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return f"{int(axles)}AxlesTruck" if axles.is_integer() and 2 <= axles <= 9 else None
    kind = str(field(config, "vehicle_type", "type", "vehicle_class", "class") or "")
    exact = re.fullmatch(r"([2-9])axles?truck", re.sub(r"[^a-z0-9]", "", kind.casefold()))
    return f"{exact[1]}AxlesTruck" if exact else None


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


def motion_fields(record):
    speed = field(record, "speed_kmh", "speed_kph")
    mph = field(record, "speed_mph") if speed is None else None
    try:
        speed = float(mph) * 1.609344 if mph is not None else float(speed)
        if not math.isfinite(speed) or not 0 <= speed <= 160:
            speed = None
    except (ValueError, TypeError):
        speed = None
    ignition = str(field(record, "ignition_on", "ignition", "engine_on", "engine_status")).strip().lower()
    if ignition in ("off", "false", "0", "stopped", "engine_off"):
        return speed, False
    if ignition in ("on", "true", "1", "running", "engine_on"):
        return speed, True
    return speed, None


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
        speed, ignition = motion_fields(item)
        parsed.append(Point(vehicle_id, lat, lon, t, submicrosecond_ns, speed, ignition))

    parsed.sort(key=lambda point: (point.timestamp, point.submicrosecond_ns, point.latitude, point.longitude,
                                   point.speed_kmh is None, point.ignition_on is None))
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


def point_in_ring(lat, lon, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, [*ring[1:], ring[0]]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (x2-x1)*(lat-y1)/(y2-y1):
            inside = not inside
    return inside


def trip_facilities(raw):
    if isinstance(raw, dict):
        raw = raw.get("features", [])
    facilities = []
    for feature in raw or ():
        props = feature.get("properties", feature)
        kind = str(props["kind"]).strip().lower()
        if kind not in {"depot", "customer", "port", "intermodal", "truck_stop", "rest_area"}:
            raise ValueError(f"Unknown trip geofence kind: {kind}")
        geometry = feature.get("geometry") or {}
        shape = geometry.get("type")
        coords = geometry.get("coordinates")
        if shape == "Polygon":
            polygons = [coords]
        elif shape == "MultiPolygon":
            polygons = coords
        else:
            raise ValueError("Trip geofences require GeoJSON Polygon or MultiPolygon geometry")
        # Ignore optional elevations while retaining exterior and interior rings.
        rings = [[[(float(point[0]), float(point[1])) for point in ring] for ring in polygon] for polygon in polygons]
        if not rings or any(not polygon or any(len(ring) < 4 for ring in polygon) for polygon in rings):
            raise ValueError("Trip geofence polygon has an invalid ring")
        outer = [point for polygon in rings for point in polygon[0]]
        lon, lat = zip(*outer)
        facilities.append((str(props["id"]), kind, rings, (min(lat), max(lat), min(lon), max(lon))))
    return facilities


def facility_at(point, facilities):
    for facility_id, kind, polygons, (south, north, west, east) in facilities:
        if not (south <= point.latitude <= north and west <= point.longitude <= east):
            continue
        if any(point_in_ring(point.latitude, point.longitude, polygon[0])
               and not any(point_in_ring(point.latitude, point.longitude, hole) for hole in polygon[1:])
               for polygon in polygons):
            return facility_id, kind
    return None, None


def stopped(point):
    return point.ignition_on is False or point.speed_kmh is not None and point.speed_kmh < LOW_SPEED_KMH


def classify_stay(minutes, facility_kind):
    if facility_kind == "depot" and minutes >= DEPOT_STOP_MINUTES:
        return "trip_end"
    if facility_kind in {"customer", "port", "intermodal"} and minutes >= FACILITY_STOP_MINUTES:
        return "trip_end"
    return "trip_end" if minutes >= OVERNIGHT_MINUTES else "mid_trip"


def merge_facility_stays(stops: list[Stop], points: list[Point], locations) -> list[Stop]:
    merged = []
    for stop in sorted((item for item in stops if item.kind == "stationary"),
                       key=lambda item: (item.first_index, item.split_index)):
        if merged:
            previous = merged[-1]
            start_index = previous.split_index - 1
            end_index = stop.first_index
            same_facility = (previous.facility_id is not None
                             and previous.facility_id == stop.facility_id)
            valid_indices = (0 <= start_index <= end_index < len(points))
            if same_facility and valid_indices:
                transfer = points[end_index].timestamp - points[start_index].timestamp
                transfer_points = range(start_index, end_index + 1)
                same_boundary = all(locations[index] == locations[start_index]
                                    and locations[index][0] == previous.facility_id
                                    for index in transfer_points)
                distance = sum(km(points[index], points[index + 1])
                               for index in range(start_index, end_index))
                if (same_boundary and locations[start_index][1] == locations[end_index][1]
                        and timedelta(0) <= transfer <= timedelta(minutes=MAX_YARD_TRANSFER_MINUTES)
                        and distance * 1000 <= MAX_YARD_TRANSFER_METERS):
                    minutes = (stop.end - previous.start).total_seconds() / 60
                    facility_kind = locations[start_index][1]
                    merged[-1] = Stop(
                        kind="stationary", start=previous.start, end=stop.end, minutes=minutes,
                        split_index=stop.split_index, gap_km=previous.gap_km + distance + stop.gap_km,
                        note="Merged brief movement between stays inside the same facility",
                        confidence=("intermittent_stationary_cluster"
                                    if "intermittent_stationary_cluster" in (previous.confidence, stop.confidence)
                                    else "observed_stationary_cluster"),
                        facility_id=previous.facility_id,
                        classification=classify_stay(minutes, facility_kind),
                        first_index=previous.first_index,
                    )
                    continue
        merged.append(stop)
    return merged


def detect_stops(points: list[Point], cruise_kmh: float, stop_radius_m: float = STOP_RADIUS_M,
                 silence_seconds: float = REPORTING_GAP_SECONDS, *, facilities=()) -> tuple[list[Stop], list[dict]]:
    stops: list[Stop] = []
    warnings: list[dict] = []
    locations = [facility_at(point, facilities) for point in points] if facilities else [(None, None)]*len(points)
    i = 0
    while i < len(points)-1:
        anchor = points[i]
        facility_id, kind = locations[i]
        radius = stop_radius_m if not facility_id else min(75.0, stop_radius_m)
        j = i+1
        path_km = 0.0
        stationary_seconds = 0.0
        sparse = False
        moving_since = None
        while j < len(points):
            before, after = points[j-1], points[j]
            elapsed = (after.timestamp-before.timestamp).total_seconds()
            if elapsed <= 0:
                break
            step = km(before, after)
            if elapsed >= silence_seconds:
                if elapsed > MAX_STAY_SAMPLE_GAP_SECONDS or step > .075 or km(anchor, after) > .075:
                    break
                sparse = True
            same_yard = (facility_id is not None and locations[j][0] == facility_id
                         and kind in {"depot", "customer", "port", "intermodal"})
            moving = (after.speed_kmh is not None and after.speed_kmh >= LOW_SPEED_KMH and not stopped(after)
                      or same_yard and not (stopped(before) and stopped(after)) and step > .020)
            moving_since = (moving_since or before.timestamp) if moving else None
            if step / (elapsed/3600) > 160 or (moving and not same_yard):
                break
            if moving_since is not None and after.timestamp-moving_since > timedelta(minutes=MAX_YARD_TRANSFER_MINUTES):
                break
            if km(anchor, after)*1000 > (MAX_YARD_TRANSFER_METERS if same_yard else radius):
                break
            path_km += step
            if not moving and (step <= .020 or stopped(before) and stopped(after)):
                stationary_seconds += elapsed
            j += 1
        last = j-1
        if last > i:
            end = points[last]
            minutes = (end.timestamp-anchor.timestamp).total_seconds()/60
            # Slow directional progress through a queue is movement, even inside the radius.
            net_km = km(anchor, end)
            directional = net_km > .075 and path_km > 0 and net_km/path_km > .75
            yard_dwell = facility_id and locations[last][0] == facility_id and stationary_seconds >= MIN_STOP_MINUTES*60
            if minutes >= MIN_STOP_MINUTES and (not directional or yard_dwell):
                centroid = replace(anchor, latitude=sum(p.latitude for p in points[i:j])/(j-i),
                                   longitude=sum(p.longitude for p in points[i:j])/(j-i))
                snapped_id, snapped_kind = facility_at(centroid, facilities)
                chosen_id, chosen_kind = (snapped_id, snapped_kind) if snapped_id else (facility_id, kind)
                stops.append(Stop("stationary", anchor.timestamp, end.timestamp, minutes, j,
                                  note="Observed stay within position radius or facility",
                                  confidence="intermittent_stationary_cluster" if sparse else "observed_stationary_cluster",
                                  facility_id=chosen_id, classification=classify_stay(minutes, chosen_kind),
                                  first_index=i))
                i = last
                continue
        i += 1

    for idx, (a, b) in enumerate(zip(points, points[1:])):
        seconds = (b.timestamp-a.timestamp).total_seconds()
        if seconds <= 0:
            continue
        dist = km(a, b)
        jump = dist >= 5 and dist/(seconds/3600) > 160
        confidence = ("discontinuous_gps_trace" if jump else "likely_stop" if dist <= .075
                      else "ambiguous_gps_silence")
        if jump:
            stops.append(Stop("discontinuity", a.timestamp, b.timestamp, 0, idx+1, dist,
                              "Straight-line speed exceeds 160 km/h", confidence,
                              classification="coverage_break", first_index=idx))
        if seconds < silence_seconds:
            continue
        estimated = max(0.0, seconds/60-(dist/cruise_kmh)*60)
        warnings.append({"type": "gps_gap", "start": iso(a.timestamp), "end": iso(b.timestamp),
                         "gap_minutes": round(seconds/60, 2), "distance_km": round(dist, 3),
                         "confidence": confidence, "estimated_stop_minutes": round(estimated, 2),
                         "note": "Elapsed time between pings. Travel and idle are unknown."})
        if jump:
            continue
        facility_id, kind = locations[idx]
        parked_at_facility = (facility_id is not None and locations[idx+1][0] == facility_id
                              and dist <= .075 and stopped(a) and stopped(b)
                              and classify_stay(estimated, kind) == "trip_end")
        overnight = estimated >= OVERNIGHT_MINUTES and dist <= .075
        if parked_at_facility or overnight:
            stops.append(Stop("silent_gap", a.timestamp, b.timestamp, estimated, idx+1, dist,
                              "Likely stop inferred from both GPS endpoints", confidence,
                              facility_id if locations[idx+1][0] == facility_id else None,
                              "trip_end", idx))
        elif seconds > MAX_CORRIDOR_GAP_SECONDS:
            stops.append(Stop("silent_gap", a.timestamp, b.timestamp, estimated, idx+1, dist,
                              "Extended interval with unknown route", confidence,
                              classification="coverage_break", first_index=idx))
    non_stationary = [stop for stop in stops if stop.kind != "stationary"]
    stationary = merge_facility_stays(stops, points, locations)
    return [*stationary, *non_stationary], warnings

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


def stay_trip_summary(points, start, end, stops, vehicle_id):
    stops_here = [stop for stop in stops if stop.classification != "coverage_break"
                  and start <= stop.first_index < end and stop.split_index <= end]
    origin = next((stop for stop in stops if stop.classification == "trip_end" and stop.split_index == start), None)
    origin = origin or next((stop for stop in stops_here if stop.first_index == start
                             and stop.kind == "stationary"), None)
    destination = next((stop for stop in stops if stop.classification == "trip_end" and stop.split_index == end), None)
    if destination is None:
        destination = next((stop for stop in stops_here if stop.kind == "stationary" and stop.split_index == end), None)

    def stay_id(stop):
        if stop is None:
            return None
        key = f"{vehicle_id}|{point_time(points[stop.first_index])}|{stop.facility_id or ''}"
        return f"stay_{hashlib.sha256(key.encode()).hexdigest()[:14]}"

    idle = driving = gap_seconds = 0.0
    gap_count = 0
    stationary = iter(sorted((stop for stop in stops_here if stop.kind == "stationary"),
                             key=lambda stop: stop.first_index))
    stay = next(stationary, None)
    for i in range(start, end-1):
        a, b = points[i], points[i+1]
        elapsed = (b.timestamp-a.timestamp).total_seconds()
        if elapsed <= 0:
            continue
        if elapsed >= REPORTING_GAP_SECONDS:
            gap_count += 1
            gap_seconds += elapsed
            continue
        while stay and i+1 >= stay.split_index:
            stay = next(stationary, None)
        in_stay = stay and stay.first_index <= i
        moved = km(a, b) > .020
        if stopped(a) and stopped(b) or not moved and (in_stay or b.speed_kmh is None or stopped(b)):
            idle += elapsed
        else:
            driving += elapsed
    return {
        "origin_stay_id": stay_id(origin), "dest_stay_id": stay_id(destination),
        "origin_facility_id": origin.facility_id if origin else None,
        "dest_facility_id": destination.facility_id if destination else None,
        "driving_seconds": round(driving, 3), "idle_seconds": round(idle, 3),
        "gps_gap_count": gap_count, "gps_gap_seconds": round(gap_seconds, 3),
        "low_speed_ping_count": sum(p.speed_kmh is not None and p.speed_kmh < LOW_SPEED_KMH for p in points[start:end]),
        "ignition_off_ping_count": sum(p.ignition_on is False for p in points[start:end]),
    }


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
                  min_trip_km: float = MIN_TRIP_KM, min_trip_points: int = 2,
                  recover_verified_ticket_segments: bool = False, *,
                  bridge_guard=None, length_stop_allowed=None, geofences=None) -> dict:
    cls, (cruise, tollguru_type) = vehicle_class(config)
    min_trip_km = max(MIN_TRIP_KM, min_trip_km)
    facilities = trip_facilities(geofences if geofences is not None else config.get("trip_geofences"))
    stops, warnings = detect_stops(points, cruise, facilities=facilities)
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
        if known_ticket and stop.kind != "discontinuity":
            protected_indexes.add(idx)
            decisions[idx] = "known_ticket_interval"
            continue
        if stop.classification == "mid_trip":
            continue
        if stop.classification == "trip_end":
            length_stops[idx] = stop
        previous = boundaries.get(idx)
        if previous is None or (stop.kind == "discontinuity", stop.classification == "trip_end", stop.minutes) > (
            previous.kind == "discontinuity", previous.classification == "trip_end", previous.minutes):
            boundaries[idx] = stop

    cuts = []
    for idx in sorted(boundaries):
        nearby = cuts and idx - cuts[-1] <= 3 and (
            points[idx].timestamp - points[cuts[-1]].timestamp
        ).total_seconds() <= 120
        if nearby and boundaries[idx].classification != "coverage_break":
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
            if (absorbed and absorbed[-1][1] == start and boundaries[start].classification != "coverage_break"
                    and points[start].timestamp - points[start-1].timestamp <= timedelta(hours=6)):
                prior, _ = absorbed[-1]
                absorbed[-1] = (prior, end)
                decisions[start] = "fragment_merged_previous"
                recovered.append(dict(record, decision=decisions[start]))
            elif pos + 1 < len(sections) and boundaries[end].classification != "coverage_break":
                _, following = sections[pos + 1]
                sections[pos + 1] = (start, following)
                decisions[end] = "fragment_merged_next"
                recovered.append(dict(record, decision=decisions[end]))
            elif not fragment_reason(start, end, 2, min_trip_km):
                absorbed.append((start, end))
                recovered.append(dict(record, decision="kept_short_trip"))
            else:
                unpriceable.append(dict(record, status="unpriceable",
                                        reason=fragment_reason(start, end, 2, min_trip_km)))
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
            if middle != start or boundaries[start].kind == "discontinuity":
                merged.append((start, end))
                continue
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
                        if not fragment_reason(start, idx, 2, min_trip_km)
                        and not fragment_reason(idx, end, 2, min_trip_km)), None)
            if cut is None:
                break
            trip = info(start, cut)
            trip.update(stay_trip_summary(points, start, cut, stops, vehicle_id))
            trips.append(trip)
            decisions[cut] = "length_split"
            start = cut
        trip = info(start, end)
        trip.update(stay_trip_summary(points, start, end, stops, vehicle_id))
        trips.append(trip)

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
        "threshold_minutes": MIN_STOP_MINUTES, "threshold_source": "classified_stays",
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


def crossing_ticket_intervals(events, left, right):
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
    return intervals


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

    def boundary(self, a, b, *, confirm_full=False):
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
        intervals = crossing_ticket_intervals(events, left, right)
        if intervals and confirm_full:
            full_left, full_right = a["points"], b["points"]
            full_reply, full_calls = self.price(
                point_csv(full_left + full_right), a["tollguru_type"], a["trip_id"]
            )
            calls += full_calls
            full_events = toll_events(full_reply)
            if full_events is None:
                return "bridge_deferred", calls, []
            intervals = crossing_ticket_intervals(full_events, full_left, full_right)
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
    ap.add_argument("--trip-geofences", help="GeoJSON facility polygons with id and kind")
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
                             min_trip_km=args.min_trip_km, bridge_guard=guard,
                             geofences=json.loads(Path(args.trip_geofences).read_text(encoding="utf-8"))
                             if args.trip_geofences else None)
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
