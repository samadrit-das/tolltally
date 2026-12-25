from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.error import URLError

from pymongo import UpdateOne

from database.mongodb import Store, clean
from ingestion.gps_ingestion import _parse_timestamp
from ingestion.identifiers import identifier
from reconciliation.assignment import unambiguous_assignments
from reconciliation.plaza_mapping import endpoint_record, endpoint_time, provider_pair
from reconciliation.status_classifier import AXLE_CLASSES, coordinates, event_rates, timestamp
from toll_processing.toll_calculator import price_trip
from trip_processing.trip_adapter import engine_module


CACHE_NAME = "tollmatch_class_pricing_cache"


def match_repriced_passages(original, alternate):
    by_plaza = defaultdict(list)
    for event in alternate:
        by_plaza[provider_pair(event)].append(event)
    choices, rows = {}, {event["event_id"]: event for event in alternate}
    for i, original_event in enumerate(original):
        pair = provider_pair(original_event)
        original_time = timestamp(original_event.get("timestamp"))
        if not original_time or not pair[1]:
            continue
        choices[i] = {}
        for event in by_plaza[pair]:
            observed = timestamp(event.get("timestamp"))
            if not observed or bool(original_event.get("distance_based")) != bool(event.get("distance_based")):
                continue
            difference = abs((observed-original_time).total_seconds())
            if difference > 120:
                continue
            if original_event.get("distance_based"):
                original_entry = endpoint_time(endpoint_record(original_event, "entry"))
                entry = endpoint_time(endpoint_record(event, "entry"))
                if not pair[0] or not entry or not original_entry or abs((entry-original_entry).total_seconds()) > 120:
                    continue
            choices[i][event["event_id"]] = round(difference*1000)
    links, _ = unambiguous_assignments({i: options for i, options in choices.items() if options})
    return {original[i]["event_id"]: event_rates(rows[event_id]) for i, event_id in links.items()}


def load_gps_traces(store, trips, default_timezone=None):
    sources = defaultdict(lambda: defaultdict(list))
    traces = {}
    for trip in trips:
        ref = trip.get("gps_points_ref") or {}
        if ref.get("collection"):
            source = ref.get("database", store.db.name), ref["collection"], ref.get("run_id")
            unit = identifier(ref.get("unit_id") or trip["vehicle_id"])
            sources[source][unit].append(trip)
        elif trip.get("gps_points"):
            traces[trip["trip_id"]] = trip["gps_points"]
    for (database, name, run), units in sources.items():
        fields, _, _ = Store.discover_gps_schema(store.client, database, name)
        unit_field, time_field = fields["unit"], fields["gps_timestamp"]
        lat_field, lon_field = fields["latitude"], fields["longitude"]
        bounds = {unit: (min(timestamp(trip["start"]) for trip in group),
                         max(timestamp(trip["end"]) for trip in group)) for unit, group in units.items()}
        normalized = {"$trim": {"input": {"$convert": {"input": f"${unit_field}", "to": "string",
                                                         "onError": "", "onNull": ""}}}}
        query = {"$expr": {"$in": [normalized, list(units)]}}
        if run:
            query["run_id"] = run
        projection = {key: 1 for key in (unit_field, time_field, lat_field, lon_field, "time_zone", "timezone", "tz")}
        projection["_id"] = 0
        points = defaultdict(set)
        with store.client[database][name].find(query, projection).batch_size(10000) as cursor:
            for row in cursor:
                unit = identifier(row.get(unit_field))
                if unit not in units:
                    continue
                local_zone = row.get("time_zone") or row.get("timezone") or row.get("tz") or default_timezone
                try:
                    stamp = _parse_timestamp(row.get(time_field), local_zone)
                except ValueError:
                    continue
                if not stamp or not bounds[unit][0] <= stamp <= bounds[unit][1]:
                    continue
                position = coordinates({"latitude": row.get(lat_field), "longitude": row.get(lon_field)})
                if position:
                    points[unit].add((stamp, *position))
        for unit, group in units.items():
            records = sorted(points.pop(unit, ()))
            time_key = lambda row: row[0]
            for trip in group:
                start, end = timestamp(trip["start"]), timestamp(trip["end"])
                chunk = records[bisect_left(records, start, key=time_key):bisect_right(records, end, key=time_key)]
                if not chunk or chunk[0][0] != start or chunk[-1][0] != end:
                    continue
                trace = [{"timestamp": stamp, "latitude": lat, "longitude": lon, "vehicle_id": unit}
                         for stamp, lat, lon in chunk]
                count = trip.get("gps_point_count")
                if count is not None and len(trace) != count:
                    adjusted, _ = engine_module().clean_points(trace, unit)
                    if len(adjusted) != count or not adjusted or adjusted[0].timestamp != start or adjusted[-1].timestamp != end:
                        continue
                    trace = [{"timestamp": point.timestamp, "latitude": point.latitude, "longitude": point.longitude}
                             for point in adjusted]
                traces[trip["trip_id"]] = trace
    return traces


def reprice_linked_trips(store, run_id, linked, original_events, *, url, key, workers, request_rates,
                         gps_timezone=None, progress=None):
    trips = {trip["trip_id"]: trip for _, trip, _, _ in linked.values()}
    original = defaultdict(list)
    for event in original_events:
        if event.get("trip_id") in trips:
            original[event["trip_id"]].append(event)
    collection = store.db[CACHE_NAME]
    cache = {(doc["trip_id"], doc["axle_class"]): doc["events"]
             for doc in collection.find({"run_id": run_id, "trip_id": {"$in": list(trips)}}, {"_id": 0})}
    counts = Counter()
    tasks = []
    native_cache = []
    alternatives = defaultdict(dict)
    provable = {(trip_id, trip.get("tollguru_type")) for trip_id, trip in trips.items()
                if trip.get("pricing_status") == "completed" and trip.get("tollguru_type") in AXLE_CLASSES}
    for trip_id, trip in trips.items():
        for kind in AXLE_CLASSES:
            if (trip_id, kind) in cache:
                alternatives[trip_id][kind] = cache[(trip_id, kind)]
                counts["cache_hits"] += 1
            elif (trip_id, kind) in provable:
                alternatives[trip_id][kind] = original[trip_id]
                counts["original_pricing_reused"] += 1
                criteria = {"run_id": run_id, "trip_id": trip_id, "axle_class": kind}
                native_cache.append(UpdateOne(criteria, {"$setOnInsert": {
                    "events": clean(original[trip_id]), "source": "saved_original",
                }}, upsert=True))
            elif request_rates:
                tasks.append((trip_id, kind))
            else:
                counts["no_cached_price"] += 1

    if request_rates:
        collection.create_index([("run_id", 1), ("trip_id", 1), ("axle_class", 1)], unique=True)
        if native_cache:
            collection.bulk_write(native_cache, ordered=False)
    if tasks and request_rates and url and key:
        traces = load_gps_traces(store, (trips[trip_id] for trip_id in sorted({tid for tid, _ in tasks})), gps_timezone)
        stopped = Event()

        def price_one(task):
            trip_id, kind = task
            if trip_id not in traces:
                return task, None, "saved_trace_unverified"
            if stopped.is_set():
                return task, None, "provider_stopped"
            trip = dict(trips[trip_id], tollguru_type=kind, gps_points=traces[trip_id])
            try:
                events, meta = price_trip(trip, run_id, url, key)
            except (OSError, URLError, ValueError):
                stopped.set()
                return task, None, "provider_request_failed"
            http = meta.get("http_status")
            if http in (401, 403, 429):
                stopped.set()
            if meta["status"] != "completed":
                return task, None, f"provider_http_{http}" if http else "provider_incomplete"
            return task, events, "repriced"

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for done, ((trip_id, kind), events, state) in enumerate(pool.map(price_one, tasks), 1):
                counts[state] += 1
                if events is not None:
                    alternatives[trip_id][kind] = events
                    cache_id = {"run_id": run_id, "trip_id": trip_id, "axle_class": kind}
                    collection.update_one(cache_id, {"$set": {"events": clean(events)}}, upsert=True)
                if progress and (done % 50 == 0 or done == len(tasks)):
                    progress(done, len(tasks), counts)
    elif tasks:
        counts["provider_not_configured"] += len(tasks)

    output = defaultdict(dict)
    for trip_id, by_class in alternatives.items():
        for kind, events in by_class.items():
            for event_id, pair in match_repriced_passages(original[trip_id], events).items():
                output[event_id][kind] = pair
    counts["passages_with_all_classes"] = sum(set(AXLE_CLASSES) <= set(rates) for rates in output.values())
    return output, dict(counts)
