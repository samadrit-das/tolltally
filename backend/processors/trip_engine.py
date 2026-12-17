#!/usr/bin/env python3
"""TollTally Day 2: GPS -> vehicle-specific journeys -> TollGuru CSVs.

No network calls unless --send is specified. MongoDB is read-only.
Uses only Python stdlib for processing; pymongo for --mongo-uri, requests for --send.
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
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_API_URL = (
    "https://3di52e4ncxkzhe4ojblouuwxgi0mhpgr.lambda-url.ap-south-1.on.aws/"
    "3001/gps-tracks-csv-upload-intermediate"
)

# Default minutes, lower minutes, upper minutes, cruise speed km/h, fallback provider type.
CLASSES = {
    "car": (10.0, 5.0, 20.0, 55.0, "2AxlesAuto"),
    "truck2": (20.0, 10.0, 45.0, 65.0, "2AxlesTruck"),
    "truck3plus": (60.0, 40.0, 120.0, 60.0, "3AxlesTruck"),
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


def utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, tz=timezone.utc)
    else:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def km(a: Point, b: Point) -> float:
    r = 6371.0088
    dlat = math.radians(b.latitude - a.latitude)
    dlon = math.radians(b.longitude - a.longitude)
    h = (math.sin(dlat / 2) ** 2 + math.cos(math.radians(a.latitude))
         * math.cos(math.radians(b.latitude)) * math.sin(dlon / 2) ** 2)
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def field(record: dict, *names: str) -> Any:
    norm = {str(k).lower().replace("_", "").replace(" ", ""): v
            for k, v in record.items()}
    for name in names:
        value = norm.get(name.lower().replace("_", "").replace(" ", ""))
        if value is not None and str(value).strip():
            return value
    return None


def vehicle_class(config: dict) -> tuple[str, tuple]:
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
        # Unknown types must not silently receive car thresholds.
        raise ValueError(f"Unknown vehicle configuration: {config}. Supply type/axles in vehicles.csv")
    default, lower, upper, cruise, provider = CLASSES[key]
    if explicit:
        axle_count, kind = explicit.groups()
        provider = f"{axle_count}Axles{PROVIDER_SUFFIX[kind]}"
    elif provider.endswith("Truck") and axles is not None and 2 <= axles <= 9:
        provider = f"{axles}AxlesTruck"
    return key, (default, lower, upper, cruise, provider)


def clean_points(raw: list[dict], vehicle_id: str, max_kmh: float = 160.0) -> tuple[list[Point], dict]:
    stats = Counter()
    parsed: list[Point] = []
    previous_input_time: datetime | None = None
    for item in raw:
        try:
            if str(field(item, "vehicle_id", "vehicleid") or vehicle_id) != vehicle_id:
                continue
            lat = float(field(item, "latitude", "lat"))
            lon = float(field(item, "longitude", "lon", "lng"))
            t = utc(field(item, "timestamp", "time", "recorded_at"))
            if not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180) or lat == 0 or lon == 0:
                stats["invalid_coordinates"] += 1
                continue
        except (ValueError, TypeError, OverflowError):
            stats["invalid_records"] += 1
            continue
        if previous_input_time is not None and t < previous_input_time:
            stats["out_of_order_dropped"] += 1
            continue
        previous_input_time = t
        parsed.append(Point(vehicle_id, lat, lon, t))

    # MongoDB is queried in timestamp order; CSV input must already be chronological.
    unique = []
    seen = set()
    for p in parsed:
        key = (p.timestamp, p.latitude, p.longitude)
        if key in seen:
            stats["exact_duplicates"] += 1
            continue
        if unique and p.timestamp == unique[-1].timestamp:
            stats["same_time_conflicts"] += 1
            continue
        seen.add(key)
        unique.append(p)

    # Remove isolated spike A -> B -> C, where A/C are near and both legs impossible.
    # Never delete an endpoint or silently bridge a long interval.
    i = 1
    while i < len(unique) - 1:
        a, b, c = unique[i-1], unique[i], unique[i+1]
        left_h = (b.timestamp - a.timestamp).total_seconds() / 3600
        right_h = (c.timestamp - b.timestamp).total_seconds() / 3600
        if 0 < left_h <= 0.25 and 0 < right_h <= 0.25:
            ab, bc, ac = km(a, b), km(b, c), km(a, c)
            if ab / left_h > max_kmh and bc / right_h > max_kmh and ac <= 0.1:
                unique.pop(i)
                stats["isolated_spikes"] += 1
                continue
        i += 1
    return unique, dict(stats)


def detect_stops(points: list[Point], cruise_kmh: float, stop_radius_m: float = 60.0,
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


def otsu_threshold(values: list[float], default: float, lower: float, upper: float) -> tuple[float, str]:
    if len(values) < 20:
        return default, "class_default_insufficient_stops"
    values = sorted(math.log(max(v, 0.01)) for v in values)
    best_score, best_split = -1.0, -1
    for idx in range(3, len(values)-3):
        if values[idx] == values[idx-1]:
            continue
        left, right = values[:idx], values[idx:]
        score = (len(left) * len(right) / len(values)**2) * (statistics.mean(right) - statistics.mean(left))**2
        if score > best_score:
            best_score, best_split = score, idx
    if best_split < 0:
        return default, "class_default_no_distinct_groups"
    left, right = values[:best_split], values[best_split:]
    # Separation of the clusters in log space, not just a high Otsu score.
    if math.exp(statistics.mean(right) - statistics.mean(left)) < 2.5:
        return default, "class_default_weak_separation"
    # Geometric midpoint between the two groups' adjacent boundaries.
    candidate = math.exp((values[best_split-1] + values[best_split]) / 2)
    return max(lower, min(upper, candidate)), "learned_otsu_log"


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
                  recover_verified_ticket_segments: bool = False) -> dict:
    cls, (default, low, high, cruise, tollguru_type) = vehicle_class(config)
    stops, warnings = detect_stops(points, cruise)
    threshold, threshold_source = otsu_threshold([s.minutes for s in stops if s.kind != "discontinuity"], default, low, high)

    # One boundary per index. Prevent stops splitting inside a ticket road where
    # a known entry/exit protected interval is supplied.
    boundaries: dict[int, Stop] = {}
    protected_skips = 0
    for stop in stops:
        discontinuity = stop.kind == "discontinuity"
        if (not discontinuity and stop.minutes < threshold) or not (0 < stop.split_index < len(points)):
            continue
        boundary_time = points[stop.split_index].timestamp
        if not discontinuity and any(start <= boundary_time <= end for start, end in protected):
            protected_skips += 1
            continue
        previous = boundaries.get(stop.split_index)
        if previous is None or discontinuity or (previous.kind != "discontinuity" and stop.minutes > previous.minutes):
            boundaries[stop.split_index] = stop

    # A silent gap and a stationary cluster can describe the same single stop.
    # Coalesce neighbouring boundary candidates to avoid creating one-point trips.
    merged: dict[int, Stop] = {}
    for idx in sorted(boundaries):
        if merged:
            prev_idx = next(reversed(merged))
            nearby = (idx - prev_idx <= 3 and
                      (points[idx].timestamp - points[prev_idx].timestamp).total_seconds() <= 120)
            if nearby and boundaries[idx].kind != "discontinuity":
                # Keep the earliest boundary, normally the silent-gap boundary.
                continue
        merged[idx] = boundaries[idx]
    boundaries = merged

    starts = [0] + sorted(boundaries)
    ends = sorted(boundaries) + [len(points)]
    trips = []
    discarded = []
    for start_idx, end_idx in zip(starts, ends):
        section = points[start_idx:end_idx]
        if not section:
            continue
        distance = cleaned_distance_km(section)
        reason = None
        if len(section) < min_trip_points:
            reason = "too_few_points"
        elif distance < min_trip_km:
            reason = "under_minimum_movement"
        verified_tickets = [
            {"start": iso(start), "end": iso(end)} for start, end in protected
            if section[0].timestamp <= start < end <= section[-1].timestamp
        ]
        recovered = bool(reason and recover_verified_ticket_segments and verified_tickets and len(section) >= 2 and distance >= 0.1)
        # Robust idempotent ID: same vehicle & start time -> same ID on rerun.
        # Hash suffix avoids collisions if vehicle IDs contain punctuation.
        first = section[0].timestamp
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", vehicle_id)
        digest = hashlib.sha256(f"{vehicle_id}|{iso(first)}".encode()).hexdigest()[:10]
        trip_id = f"{safe_id}_{first.strftime('%Y%m%dT%H%M%SZ')}_{digest}"
        info = {"trip_id": trip_id, "vehicle_id": vehicle_id,
                "vehicle_class": cls, "tollguru_type": tollguru_type,
                "start": iso(first), "end": iso(section[-1].timestamp),
                "gps_points": len(section), "distance_km": round(distance, 3),
                "boundary_before": asdict(boundaries[start_idx]) if start_idx in boundaries else None,
                "points": section}
        if reason and not recovered:
            info["reason"] = reason
            info["context"] = {
                "previous_observation": iso(points[start_idx - 1].timestamp) if start_idx else None,
                "next_observation": iso(points[end_idx].timestamp) if end_idx < len(points) else None,
                "boundary_after": asdict(boundaries[end_idx]) if end_idx in boundaries else None,
                "verified_ticket_intervals": verified_tickets,
            }
            discarded.append(info)
        else:
            if recovered:
                info["recovered_from"] = reason
                info["verified_ticket_intervals"] = verified_tickets
            trips.append(info)

    return {"vehicle_id": vehicle_id, "class": cls, "tollguru_type": tollguru_type,
            "threshold_minutes": round(threshold, 2), "threshold_source": threshold_source,
            "total_clean_points": len(points), "stop_count": len(stops),
            "protected_splits_avoided": protected_skips,
            "stops": [asdict(s) for s in stops], "warnings": warnings,
            "trips": trips, "skipped": discarded}


def point_csv(points: list[Point]) -> str:
    f = io.StringIO(newline="")
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["latitude", "longitude", "timestamp"])
    for p in points:
        w.writerow([f"{p.latitude:.7f}", f"{p.longitude:.7f}", iso(p.timestamp)])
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
        records = [r for r in records if (lambda t: t.strftime("%Y-%m-%d") == date)(utc(field(r, "timestamp")))]
    return records, vehicle


def send_tollguru(csv_body: str, vehicle_type: str, vehicle_name: str, url: str,
                  api_key: str) -> dict:
    try:
        import requests
    except ImportError as e:
        raise SystemExit("Install requests: python -m pip install requests") from e
    response = requests.post(url,
        params={"mapProvider": "osrm", "isAsync": "false",
                "vehicle": json.dumps({"type": vehicle_type}), "vehicleName": vehicle_name},
        headers={"Content-Type": "text/csv", "x-api-key": api_key},
        data=csv_body.encode("utf-8"), timeout=120)
    try:
        data = response.json()
    except ValueError:
        data = {"body": response.text[:2000]}
    return {"http_status": response.status_code, "ok": response.ok,
            "response": data}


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
    ap.add_argument("--api-url", default=os.getenv("TOLLGURU_API_URL", DEFAULT_API_URL))
    ap.add_argument("--api-key", default=os.getenv("TOLLGURU_API_KEY"))
    args = ap.parse_args()
    if args.min_trip_km < 0:
        ap.error("--min-trip-km must not be negative")
    if args.date:
        datetime.strptime(args.date, "%Y-%m-%d")
    if args.send and not args.api_key:
        ap.error("--send needs TOLLGURU_API_KEY environment variable or --api-key")

    config = None
    if args.mongo_uri:
        raw, config = mongo_records(args.mongo_uri, args.db, args.vehicle_id, args.date)
    else:
        raw = csv_records(Path(args.gps_csv))
        if args.date:
            raw = [r for r in raw if iso(utc(field(r, "timestamp")))[:10] == args.date]
    if args.vehicles_csv:
        configs = csv_records(Path(args.vehicles_csv))
        config = next((r for r in configs if str(field(r, "vehicle_id", "vehicleid")) == args.vehicle_id), None)
    if not config:
        ap.error("Vehicle configuration missing. Provide --vehicles-csv or a MongoDB vehicles record")

    points, cleaning = clean_points(raw, args.vehicle_id)
    result = split_vehicle(points, args.vehicle_id, config,
                           load_protected(args.protected_intervals).get(args.vehicle_id, []),
                           min_trip_km=args.min_trip_km)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"vehicle_id": args.vehicle_id, "cleaning": cleaning,
                "class": result["class"], "tollguru_type": result["tollguru_type"],
                "threshold_minutes": result["threshold_minutes"],
                "threshold_source": result["threshold_source"],
                "stop_count": result["stop_count"],
                "protected_splits_avoided": result["protected_splits_avoided"],
                "warnings": result["warnings"], "trips": [], "skipped": []}
    for skipped in result["skipped"]:
        manifest["skipped"].append({k: v for k, v in skipped.items() if k != "points"})
    for trip in result["trips"]:
        body = point_csv(trip["points"])
        csv_file = out / f"{trip['trip_id']}.csv"
        csv_file.write_text(body, encoding="utf-8")
        metadata = {k: v for k, v in trip.items() if k != "points"}
        metadata["csv_file"] = str(csv_file)
        if args.send:
            response_file = out / f"{trip['trip_id']}.response.json"
            # Cache only successful existing responses.
            existing = None
            if response_file.exists():
                try:
                    existing = json.loads(response_file.read_text(encoding="utf-8"))
                except ValueError:
                    pass
            request_hash = hashlib.sha256(
                (body + "|" + trip["tollguru_type"] + "|" + args.api_url + "|osrm").encode()
            ).hexdigest()
            if existing and existing.get("ok") and existing.get("request_hash") == request_hash:
                metadata["tollguru"] = {"cached": True, "http_status": existing["http_status"]}
            else:
                response = send_tollguru(body, trip["tollguru_type"], trip["trip_id"],
                                         args.api_url, args.api_key)
                response["request_hash"] = request_hash
                response_file.write_text(json.dumps(response, indent=2), encoding="utf-8")
                metadata["tollguru"] = {"cached": False, "http_status": response["http_status"],
                                       "ok": response["ok"]}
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
