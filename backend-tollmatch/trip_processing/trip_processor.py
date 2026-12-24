from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from math import radians, sin, cos, asin, sqrt
import shutil
import sys
import threading
import time
from .trip_adapter import reconstruct

class _LocalQuality:
    def __init__(self):
        self.entries = []
    def add(self, issue_type, record_id, unit_id, reason, disposition, **extra):
        self.entries.append((issue_type, record_id, unit_id, reason, disposition, extra))

def _unit_label(unit, unit_names):
    name = (unit_names or {}).get(unit)
    if name and str(name).strip() and str(name).strip() != str(unit):
        return f"{name} ({unit})"
    return str(unit)

def _short_step(step):
    return {
        "loading gps": "loading",
        "detecting trips": "trips",
        "detecting gaps": "gaps",
        "saving trips": "saving",
        "starting": "init",
    }.get(step, step)

def _detect_unit_gaps(unit, points, unit_trips, run_id, quality, gap_minutes, zones):
    unit_gaps = []
    for a, b in zip(points, points[1:]):
        ta, tb = datetime.fromisoformat(a["timestamp"]), datetime.fromisoformat(b["timestamp"])
        seconds = (tb - ta).total_seconds()
        if seconds <= gap_minutes * 60:
            continue
        owner = next((t for t in unit_trips if t["start"] <= a["timestamp"] and b["timestamp"] <= t["end"]), None)
        gap = {
            "run_id": run_id,
            "unit_id": unit,
            "previous_timestamp": ta,
            "next_timestamp": tb,
            "duration_seconds": seconds,
            "previous_coordinates": [a["longitude"], a["latitude"]],
            "next_coordinates": [b["longitude"], b["latitude"]],
            "trip_id": owner["trip_id"] if owner else None,
            "near_toll_plaza": False,
            "possible_missed_toll": False,
            "nearby_plaza_ids": [],
        }
        # No zone geometry is invented. A configured point zone may declare radius_m.
        for zone in zones:
            loc = zone.get("location") or {}
            if loc.get("latitude") is None or loc.get("longitude") is None:
                continue
            def dist(pt):
                lat, lon = pt[1], pt[0]
                dl = radians(loc["longitude"] - lon)
                da = radians(loc["latitude"] - lat)
                h = sin(da / 2) ** 2 + cos(radians(lat)) * cos(radians(loc["latitude"])) * sin(dl / 2) ** 2
                return 12742000 * asin(sqrt(h))
            radius = float(zone.get("radius_m", 500))
            if min(dist(gap["previous_coordinates"]), dist(gap["next_coordinates"])) <= radius:
                gap["nearby_plaza_ids"].append(zone.get("plaza_id"))
                gap["near_toll_plaza"] = True
                gap["possible_missed_toll"] = True
        unit_gaps.append(gap)
        if gap["near_toll_plaza"]:
            quality.add("possible_missed_toll", f"{unit}:{ta.isoformat()}", unit, "GPS gap near configured toll zone", "retained_warning", trip_id=gap["trip_id"])
        quality.add("gps_gap", f"{unit}:{ta.isoformat()}", unit, f"GPS gap of {seconds:.0f} seconds", "retained_warning", trip_id=gap["trip_id"])
    return unit_gaps

def process_trips(grouped, vehicle_configs, run_id, quality, gap_minutes=15, toll_zones=None,
                  batch_size=None, on_batch=None, workers=1, unit_names=None, on_unit_complete=None,
                  units_list=None, gps_loader=None, unit_point_counts=None, bridge_pricing=None, trip_geofences=None):
    zones = toll_zones or []
    units = sorted(units_list) if units_list is not None else sorted(grouped)
    total = len(units)
    if unit_point_counts is not None:
        total_points = sum(int(unit_point_counts.get(u, 0)) for u in units)
    else:
        total_points = sum(len(grouped.get(u, [])) for u in units)
    effective_batch_size = max(1, int(batch_size)) if batch_size else max(1, total)
    batches = [units[i:i + effective_batch_size] for i in range(0, total, effective_batch_size)] if total else []
    total_batches = len(batches)
    effective_workers = max(1, int(workers or 1))

    started = time.monotonic()
    stop = threading.Event()
    lock = threading.Lock()
    callback_lock = threading.Lock()
    frames = "|/-\\"
    active = {}  # unit -> (step, pts)
    state = {
        "batch": 1 if total_batches else 0,
        "step": "initializing",
        "completed": 0,
        "started_units": 0,
        "points_done": 0,
        "trips": 0,
        "gaps": 0,
        "km": 0.0,
        "skipped": 0,
        "failed": 0,
        "last_width": 0,
    }

    def max_cols():
        return max(80, min(180, shutil.get_terminal_size((150, 20)).columns - 1))

    def format_loader(tick=0):
        done = state["completed"]
        left = max(0, total - done)
        elapsed = time.monotonic() - started
        avg = elapsed / done if done else 0
        eta = int(avg * left) if avg else 0
        pct = (done * 100 // total) if total else 100
        width = 18
        filled = int(width * done / total) if total else width
        bar = "#" * filled + "-" * (width - filled)
        frame = frames[tick % len(frames)] if done < total else " "
        if active:
            shown = ", ".join(f"{u}:{_short_step(st)}" for u, (st, _pts) in sorted(active.items())[:4])
            if len(active) > 4:
                shown += f" +{len(active) - 4}"
            active_text = f"active({len(active)}): {shown}"
        else:
            active_text = f"step: {state['step']}"
        line = (
            f"\r[Trip {done}/{total}] [{bar}] {frame} left:{left} ({pct}%) | "
            f"{active_text} | trips:{state['trips']} km:{state['km']:.1f} gaps:{state['gaps']} | ETA:{eta}s"
        )
        return line[:max_cols()]

    def write_loader(tick=0):
        text = format_loader(tick)
        pad = max(0, state["last_width"] - len(text) + 1)
        state["last_width"] = len(text) - 1
        print(text + (" " * pad), end="", file=sys.stderr, flush=True)

    def clear_loader():
        if state["last_width"] > 0:
            print("\r" + (" " * state["last_width"]) + "\r", end="", file=sys.stderr, flush=True)
            state["last_width"] = 0

    def log_line(message):
        with lock:
            clear_loader()
            print(message, file=sys.stderr, flush=True)
            if total and state["completed"] < total:
                write_loader(0)

    def render():
        tick = 0
        while not stop.wait(0.15):
            with lock:
                write_loader(tick)
            tick += 1

    def make_snapshot(extra=None):
        left = max(0, total - state["completed"])
        snap = {
            "batch": state["batch"],
            "total_batches": total_batches,
            "units_done": state["completed"],
            "units_left": left,
            "total_units": total,
            "gps_points_done": state["points_done"],
            "total_gps_points": total_points,
            "trips": state["trips"],
            "gaps": state["gaps"],
            "distance_km": round(state["km"], 2),
            "skipped_units": state["skipped"],
            "failed_units": state["failed"],
            "elapsed_seconds": round(time.monotonic() - started, 2),
        }
        if extra:
            snap.update(extra)
        return snap

    def process_one(unit):
        unit_started = time.monotonic()
        est_count = int((unit_point_counts or {}).get(unit, len(grouped.get(unit, []))))
        label = _unit_label(unit, unit_names)
        local_q = _LocalQuality()
        initial_step = "loading gps" if gps_loader else "detecting trips"
        with lock:
            state["started_units"] += 1
            started_idx = state["started_units"]
            left_now = max(0, total - state["completed"])
            active[unit] = (initial_step, est_count)
            clear_loader()
            print(
                f"[Trip {started_idx}/{total} | left: {left_now}] Starting trip detection for vehicle: {label} ({est_count:,} pts)",
                file=sys.stderr,
                flush=True,
            )
            write_loader(0)

        unit_points = []
        unit_count = est_count
        unit_trips = []
        unit_gaps = []
        unit_km = 0.0
        status = "completed"
        error_reason = None
        fatal_exc = None
        try:
            try:
                if gps_loader:
                    unit_points, load_stats = gps_loader(unit, local_q)
                    unit_count = int(load_stats.get("received", len(unit_points)))
                    with lock:
                        active[unit] = ("detecting trips", len(unit_points))
                else:
                    unit_points = grouped[unit]
                    unit_count = len(unit_points)
                if unit_points:
                    unit_trips = reconstruct({unit: unit_points}, vehicle_configs, bridge_pricing=bridge_pricing,
                                             trip_geofences=trip_geofences)
                    if unit_trips and unit_trips[0].get("vehicle_type_source") == "default":
                        default_type = unit_trips[0]["tollguru_type"]
                        local_q.add("default_vehicle_type", f"vehicle:{unit}", unit,
                                    f"No usable vehicle class for unit; priced as {default_type}", "default_vehicle_type_used")
                    unit_km = sum(float(t.get("distance_km") or 0.0) for t in unit_trips)
            except (ValueError, KeyError) as exc:
                status = "skipped"
                error_reason = str(exc)
                local_q.add("vehicle_classification_unavailable", f"vehicle:{unit}", unit, error_reason, "GPS_retained_trips_not_calculated")
            except Exception as exc:
                status = "failed"
                error_reason = str(exc)[:500]
                fatal_exc = exc

            if status != "failed":
                with lock:
                    active[unit] = ("detecting gaps", unit_count)
                unit_gaps = _detect_unit_gaps(unit, unit_points, unit_trips, run_id, local_q, gap_minutes, zones)

            # Release raw GPS points for this vehicle once trips/gaps are calculated.
            unit_points = []

            if on_unit_complete:
                with lock:
                    active[unit] = ("saving trips", unit_count)

            unit_elapsed = time.monotonic() - unit_started
            with callback_lock:
                for issue_type, record_id, unit_id, reason, disposition, extra in local_q.entries:
                    quality.add(issue_type, record_id, unit_id, reason, disposition, **extra)
                with lock:
                    state["completed"] += 1
                    state["points_done"] += unit_count
                    state["trips"] += len(unit_trips)
                    state["gaps"] += len(unit_gaps)
                    state["km"] += unit_km
                    if status == "skipped":
                        state["skipped"] += 1
                    elif status == "failed":
                        state["failed"] += 1
                    done_now = state["completed"]
                    left_now = max(0, total - done_now)
                    total_trips_now = state["trips"]
                    total_km_now = state["km"]
                    snapshot = make_snapshot({
                        "unit_id": unit,
                        "unit_name": (unit_names or {}).get(unit, unit),
                        "unit_status": status,
                        "unit_trips": len(unit_trips),
                        "unit_gaps": len(unit_gaps),
                        "unit_distance_km": round(unit_km, 2),
                        "unit_elapsed_seconds": round(unit_elapsed, 2),
                    })
                saved_note = ""
                if on_unit_complete:
                    on_unit_complete(unit, unit_trips, unit_gaps, status, error_reason, snapshot)
                    saved_note = " & saved"
                if status == "completed":
                    log_line(
                        f"[Trip {done_now}/{total} | left: {left_now}] Done{saved_note}: {label} | "
                        f"+{len(unit_trips)} trips (+{unit_km:.1f} km, +{len(unit_gaps)} gaps) | "
                        f"total: {total_trips_now} trips, {total_km_now:.1f} km | {unit_elapsed:.1f}s"
                    )
                elif status == "skipped":
                    log_line(
                        f"[Trip {done_now}/{total} | left: {left_now}] Skipped{saved_note}: {label} | "
                        f"{error_reason} | +{len(unit_gaps)} gaps | {unit_elapsed:.1f}s"
                    )
                else:
                    log_line(
                        f"[Trip {done_now}/{total} | left: {left_now}] Failed{saved_note}: {label} | "
                        f"{error_reason} | {unit_elapsed:.1f}s"
                    )
        finally:
            with lock:
                active.pop(unit, None)

        if fatal_exc is not None:
            raise fatal_exc
        return unit, unit_trips, unit_gaps, unit_km, status, unit_count

    results_by_unit = {}
    reporter = threading.Thread(target=render, name="tollmatch-trip-progress", daemon=True)
    with lock:
        write_loader(0)
    if total:
        reporter.start()
    try:
        for batch_index, batch_units in enumerate(batches, 1):
            batch_started = time.monotonic()
            with lock:
                state["batch"] = batch_index
                state["step"] = f"batch {batch_index}/{total_batches}"
            batch_workers = max(1, min(effective_workers, len(batch_units)))
            if batch_workers == 1:
                batch_results = [process_one(unit) for unit in batch_units]
            else:
                batch_map = {}
                with ThreadPoolExecutor(max_workers=batch_workers, thread_name_prefix="tollmatch-trip") as pool:
                    futures = [pool.submit(process_one, unit) for unit in batch_units]
                    for future in as_completed(futures):
                        res = future.result()
                        batch_map[res[0]] = res
                batch_results = [batch_map[u] for u in batch_units]

            batch_trips = []
            batch_gaps = []
            batch_km = 0.0
            batch_skipped = 0
            for unit, unit_trips, unit_gaps, unit_km, status, _count in batch_results:
                results_by_unit[unit] = (unit_trips, unit_gaps)
                batch_trips.extend(unit_trips)
                batch_gaps.extend(unit_gaps)
                batch_km += unit_km
                if status == "skipped":
                    batch_skipped += 1

            saved_note = ""
            if on_batch:
                with callback_lock:
                    with lock:
                        snapshot = make_snapshot({
                            "batch_units": list(batch_units),
                            "batch_trips": len(batch_trips),
                            "batch_gaps": len(batch_gaps),
                            "batch_distance_km": round(batch_km, 2),
                            "batch_skipped": batch_skipped,
                        })
                    on_batch(batch_index, total_batches, batch_units, batch_trips, batch_gaps, snapshot)
                    saved_note = " | saved"

            if total_batches > 1 or on_batch:
                batch_elapsed = time.monotonic() - batch_started
                with lock:
                    done_now = state["completed"]
                    left_now = max(0, total - done_now)
                    total_trips_now = state["trips"]
                    total_km_now = state["km"]
                    points_done_now = state["points_done"]
                log_line(
                    f"Batch {batch_index}/{total_batches} done | units: {done_now}/{total} (left: {left_now}, batch skip: {batch_skipped}) | "
                    f"pts: {points_done_now:,}/{total_points:,} | "
                    f"+{len(batch_trips)} trips (+{batch_km:.1f} km, +{len(batch_gaps)} gaps){saved_note} | "
                    f"total: {total_trips_now} trips, {total_km_now:.1f} km | {batch_elapsed:.1f}s"
                )
    finally:
        stop.set()
        if total:
            reporter.join()
        with lock:
            if not total:
                state["step"] = "no vehicles"
                write_loader(0)
                print(file=sys.stderr, flush=True)
            else:
                clear_loader()

    trips = [t for unit in units for t in results_by_unit.get(unit, ([], []))[0]]
    gaps = [g for unit in units for g in results_by_unit.get(unit, ([], []))[1]]
    return trips, gaps
