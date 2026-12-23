"""Thin adapter over the production TollTally trip engine."""
import importlib.util
import os
from pathlib import Path
import sys
import threading

_ENGINE_LOCK = threading.Lock()
_ENGINE_CACHE = {}

DEFAULT_VEHICLE_CONFIG = {"vehicle_type": "5AxlesTruck"}
MIN_TRIP_KM = 1.0

def engine_module():
    path = os.getenv("TOLLMATCH_TRIP_ENGINE") or str(Path(__file__).resolve().parents[2] / "backend" / "processors" / "trip_engine.py")
    with _ENGINE_LOCK:
        cached = _ENGINE_CACHE.get(path)
        if cached is not None:
            return cached
        spec = importlib.util.spec_from_file_location("tolltally_trip_engine", path)
        if not spec or not spec.loader: raise RuntimeError(f"Cannot load existing trip engine at {path}")
        module = importlib.util.module_from_spec(spec); sys.modules[spec.name]=module; spec.loader.exec_module(module)
        _ENGINE_CACHE[path] = module
        return module

def reconstruct(grouped, vehicle_configs=None, min_trip_km=MIN_TRIP_KM):
    engine = engine_module(); output = []
    for unit, raw in sorted(grouped.items()):
        points, cleaning = engine.clean_points(raw, unit)
        config = (vehicle_configs or {}).get(unit) or {}
        try:
            engine.vehicle_class(config)
            type_source = "unit_configuration"
        except ValueError:
            config = DEFAULT_VEHICLE_CONFIG
            type_source = "default"
        result = engine.split_vehicle(points, unit, config, [], min_trip_km=min_trip_km)
        for trip in result["trips"]:
            output.append({**{k:v for k,v in trip.items() if k != "points"},
                           "run_engine_cleaning": cleaning,
                           "vehicle_type_source": type_source,
                           "engine_warnings": result["warnings"],
                           "gps_points": [{"latitude":p.latitude,"longitude":p.longitude,"timestamp":engine.point_time(p)} for p in trip["points"]]})
    return output
