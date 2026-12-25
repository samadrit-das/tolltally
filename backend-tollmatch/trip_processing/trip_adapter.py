"""Thin adapter over the production TollTally trip engine."""
import importlib.util
from functools import partial
from hashlib import sha256
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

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

def ticket_bridge_pricing(api_url, api_key, output_dir):
    """Give each parallel unit its own shared-engine pricing cache."""
    if not api_url or not api_key:
        return None
    args = SimpleNamespace(api_url=api_url, api_key=api_key, send=True, max_calls=None)
    cache = Path(output_dir)

    def for_unit(unit, config):
        directory = cache / sha256(unit.encode()).hexdigest()
        directory.mkdir(parents=True, exist_ok=True)
        return engine_module().TollGuruRun(args, directory, config)

    return for_unit


def reconstruct(grouped, vehicle_configs=None, min_trip_km=MIN_TRIP_KM, *, bridge_pricing=None, trip_geofences=None):
    engine = engine_module(); output = []
    for unit, raw in sorted(grouped.items()):
        points, cleaning = engine.clean_points(raw, unit)
        config = (vehicle_configs or {}).get(unit) or {}
        try:
            engine.vehicle_class(config)
            type_source = config.get("vehicle_type_source") or "unit_configuration"
        except ValueError:
            config = {**config, **DEFAULT_VEHICLE_CONFIG}
            type_source = "default"
        pricing = bridge_pricing(unit, config) if bridge_pricing else None
        guard = partial(pricing.boundary, confirm_full=True) if pricing else None
        result = engine.split_vehicle(points, unit, config, [], min_trip_km=min_trip_km, bridge_guard=guard,
                                      geofences=trip_geofences)
        for trip in result["trips"]:
            reconstructed = {**{k:v for k,v in trip.items() if k != "points"},
                           "run_engine_cleaning": cleaning,
                           "vehicle_type_source": type_source,
                           "fleet_axle_class": engine.fleet_axle_class(config) if type_source not in ("default", "invoice_class") else None,
                           "engine_warnings": result["warnings"],
                           "gps_points": [{"latitude":p.latitude,"longitude":p.longitude,"timestamp":engine.point_time(p)} for p in trip["points"]]}
            if pricing and result["merged_boundaries"]:
                _, _, response = pricing.cached(
                    engine.point_csv(trip["points"]), trip["tollguru_type"], trip["trip_id"]
                )
                if response is not None:
                    reconstructed["_bridge_response"] = response
            output.append(reconstructed)
    return output
