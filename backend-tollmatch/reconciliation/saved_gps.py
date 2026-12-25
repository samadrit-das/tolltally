from collections import defaultdict

from database.mongodb import Store
from ingestion.gps_ingestion import _parse_timestamp
from ingestion.identifiers import identifier
from reconciliation.status_classifier import (
    GPS_WINDOW_SECONDS, INVOICE_GPS_WINDOW_SECONDS, coordinates, plaza_coordinates, plaza_distance, timestamp, GPS_RADIUS_METERS,
)


def confirm_saved_gps(store, trips, events, candidate_ids, invoices=(), source=None, default_timezone=None):
    """Read nearby raw points for candidate events and for invoices without usable trip evidence."""
    by_trip = {trip["trip_id"]: trip for trip in trips}
    sources = defaultdict(lambda: defaultdict(list))
    for event in events:
        if event.get("gps_observed_at") is not None or event["event_id"] not in candidate_ids:
            continue
        trip = by_trip.get(event.get("trip_id")) or {}
        ref = trip.get("gps_points_ref") or {}
        observed = timestamp(event.get("timestamp"))
        location = plaza_coordinates(event)
        if not ref.get("collection") or not observed or not location:
            continue
        key = (ref.get("database", store.db.name), ref["collection"], ref.get("run_id"))
        sources[key][identifier(event["unit_id"])].append(
            (observed.timestamp(), event, location, timestamp(trip["start"]), timestamp(trip["end"]))
        )
    if source:
        for invoice in invoices:
            stamp = timestamp(invoice.get("toll_timestamp"))
            unit = identifier(invoice.get("unit"))
            if stamp and unit:
                sources[source][unit].append((stamp.timestamp(), None, None, None, None))

    points = defaultdict(list)
    for (database, collection, gps_run), units in sources.items():
        try:
            fields, _, _ = Store.discover_gps_schema(store.client, database, collection)
        except ValueError:
            continue
        unit_field, time_field = fields["unit"], fields["gps_timestamp"]
        lat_field, lon_field = fields["latitude"], fields["longitude"]
        normalized = {"$trim": {"input": {"$convert": {
            "input": f"${unit_field}", "to": "string", "onError": "", "onNull": "",
        }}}}
        query = {"$expr": {"$in": [normalized, list(units)]}}
        if gps_run:
            query["run_id"] = gps_run
        projection = {field: 1 for field in (unit_field, time_field, lat_field, lon_field,
                                             "time_zone", "timezone", "tz")}
        projection["_id"] = 0
        buckets = defaultdict(list)
        for unit, records in units.items():
            for record in records:
                stamp = record[0]
                window = INVOICE_GPS_WINDOW_SECONDS if record[1] is None else GPS_WINDOW_SECONDS
                for bucket in range(int((stamp-window)//60), int((stamp+window)//60)+1):
                    buckets[(unit, bucket)].append(record)
        with store.client[database][collection].find(query, projection).batch_size(5000) as cursor:
            for row in cursor:
                local_timezone = (row.get("time_zone") or row.get("timezone") or row.get("tz")
                                  or default_timezone)
                try:
                    stamp = _parse_timestamp(row.get(time_field), local_timezone)
                except ValueError:
                    continue
                if not stamp:
                    continue
                seconds = stamp.timestamp()
                unit = identifier(row.get(unit_field))
                nearby = buckets.get((unit, int(seconds//60)))
                if not nearby:
                    continue
                position = coordinates({"latitude": row.get(lat_field), "longitude": row.get(lon_field)})
                if not position:
                    continue
                save_point = False
                for expected, event, location, start, end in nearby:
                    window = INVOICE_GPS_WINDOW_SECONDS if event is None else GPS_WINDOW_SECONDS
                    if abs(expected-seconds) > window:
                        continue
                    if event is None:
                        save_point = True
                    elif start <= stamp <= end:
                        distance = plaza_distance(position, location)
                        if event.get("gps_observed_at") is None or distance < event["gps_distance_meters"]:
                            event["gps_distance_meters"] = distance
                            event["gps_confirmed"] = distance <= GPS_RADIUS_METERS
                            event["gps_observed_at"] = stamp
                if save_point:
                    points[unit].append({"timestamp": stamp, "latitude": position[0], "longitude": position[1]})
    return points
