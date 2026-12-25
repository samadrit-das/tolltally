from collections import Counter, defaultdict
from math import atan2, cos, degrees, radians, sin

from ingestion.identifiers import identifier
from ingestion.verification import direction, plaza_key
from reconciliation.status_classifier import (
    MAP_WINDOW_SECONDS, billed_side, coordinates, entry_time_agrees, has_plaza,
    plaza_coordinates, plaza_distance, plaza_evidence, time_slice, timestamp,
)


def endpoint_record(event, side):
    raw = event.get("raw") or {}
    if event.get("distance_based"):
        if side == "entry":
            return raw.get("entry") or raw.get("start") or {}
        return raw.get("exit") or raw.get("end") or {}
    return raw


def endpoint_time(endpoint):
    arrival = endpoint.get("arrival")
    return timestamp(endpoint.get("timestamp_formatted") or endpoint.get("timestamp")
                     or endpoint.get("time") or endpoint.get("arrivalTime")
                     or (arrival.get("time") if isinstance(arrival, dict) else None))


def provider_pair(event):
    end = endpoint_record(event, "exit")
    exit_id = identifier(end.get("id") or end.get("tollId") or end.get("plazaId") or event.get("plaza_id"))
    if not event.get("distance_based"):
        return None, exit_id
    start = endpoint_record(event, "entry")
    return identifier(start.get("id") or start.get("tollId") or start.get("plazaId")), exit_id


def invoice_pair(invoice):
    codes = (identifier(invoice.get(f"{side}_plaza")) if has_plaza(invoice, side) else None
             for side in ("entry", "exit"))
    return ((identifier(invoice.get("agency")) or "").upper(), *(code.upper() if code else None for code in codes))


def bearing_at(records, stamp, location):
    if not stamp or not location:
        return None
    nearby = [(time, point) for time, point in time_slice(records, stamp, MAP_WINDOW_SECONDS)
              if plaza_distance(point, location) <= 1600]
    before = next((point for time, point in reversed(nearby) if time < stamp), None)
    after = next((point for time, point in nearby if time > stamp), None)
    if before is None or after is None or plaza_distance(before, after) < 30:
        return None
    lat, end_lat, lon_delta = radians(before[0]), radians(after[0]), radians(after[1]-before[1])
    bearing = degrees(atan2(sin(lon_delta)*cos(end_lat),
                            cos(lat)*sin(end_lat)-sin(lat)*cos(end_lat)*cos(lon_delta)))
    return bearing % 360


def compass_direction(bearing):
    return ("NB", "EB", "SB", "WB")[int(((bearing + 45) % 360) // 90)] if bearing is not None else None


def heading_at(records, stamp, location):
    return compass_direction(bearing_at(records, stamp, location))


def pair_conflict(invoice, plazas):
    return any(plaza_evidence(invoice, side, plazas)[1] == "plaza_direction_conflict"
               for side in ("entry", "exit"))


def learn_plaza_pairs(invoices, index, points, plazas, run_id):
    groups = defaultdict(list)
    nearby_by_row = {}
    for i, invoice in enumerate(invoices):
        key = invoice_pair(invoice)
        stamp = timestamp(invoice.get("toll_timestamp"))
        if not stamp or not invoice.get("unit") or not key[0] or not any(key[1:]):
            continue
        nearby = time_slice(index[1].get(invoice["unit"], ()), stamp, MAP_WINDOW_SECONDS)
        nearby_by_row[i] = {event["event_id"] for _, _, event in nearby}
        groups[key].append((i, invoice, nearby))
    maps = {}
    for key, samples in groups.items():
        votes = Counter()
        headings = defaultdict(Counter)
        locations = {}
        reviewed = {}
        seen = set()
        reviewed_seen = set()
        reviewed_headings = defaultdict(Counter)
        for _, invoice, nearby in sorted(samples, key=lambda sample: (
                sample[1].get("source_index", 0), sample[1]["record_id"])):
            billed = billed_side(invoice)
            code = invoice.get(f"{billed}_plaza")
            known = plazas.get(plaza_key(invoice.get("agency"), code, invoice.get(f"{billed}_direction")))
            known = known or plazas.get(plaza_key(invoice.get("agency"), code))
            if known and known.get("verified") and not all(key[1:]):
                pair = (None, identifier(known["provider_toll_id"]))
                reviewed[pair] = known
                locations[pair] = coordinates(known)
                for _, _, event in nearby:
                    if provider_pair(event) != pair or event["event_id"] in reviewed_seen:
                        continue
                    reviewed_seen.add(event["event_id"])
                    wanted = known.get("direction")
                    bearing = bearing_at(points.get(invoice["unit"], ()), timestamp(event["timestamp"]),
                                         plaza_coordinates(event))
                    if wanted:
                        compass = compass_direction(bearing)
                        reference = known.get("observed_bearing")
                        agrees = (bearing is not None and
                                  abs((bearing-reference+180) % 360-180) <= known.get("observed_bearing_tolerance", 15)
                                  if reference is not None else compass == wanted)
                        reviewed_headings[pair][(billed, wanted, compass, agrees)] += 1
            if pair_conflict(invoice, plazas):
                continue
            if len(nearby) != 1:
                continue
            _, (start, end, _), event = nearby[0]
            pair = provider_pair(event)
            if not pair[1] or (event.get("distance_based") and (
                not pair[0] or not all(key[1:]) or not entry_time_agrees(invoice, event, start, end, MAP_WINDOW_SECONDS)
            )):
                continue
            if event["event_id"] in seen:
                continue
            seen.add(event["event_id"])
            votes[pair] += 1
            locations.setdefault(pair, plaza_coordinates(event))
            for side in ("entry", "exit") if pair[0] else (billed,):
                expected = direction(invoice.get(f"{side}_direction"), invoice.get(f"{side}_plaza"))
                if expected:
                    endpoint = endpoint_record(event, side if pair[0] else "exit")
                    observed = heading_at(points.get(invoice["unit"], ()),
                                          endpoint_time(endpoint) or (timestamp(event["timestamp"]) if side == billed else None),
                                          coordinates(endpoint))
                    if pair not in reviewed or side != billed:
                        headings[pair][(side, expected, observed)] += 1
        if not votes and not reviewed:
            continue
        options = reviewed or votes
        pair = min(options, key=lambda item: (-votes[item], str(item)))
        agreeing, total = votes[pair], sum(votes.values())
        heading = headings[pair]
        required = {(side, wanted) for side, wanted, _ in heading}
        supported = {(side, wanted) for side, wanted, actual in heading if wanted == actual}
        direction_ok = required <= supported and not any(actual and actual != wanted for _, wanted, actual in heading)
        is_reviewed = pair in reviewed
        verified = is_reviewed or (agreeing >= 3 and agreeing*10 >= total*9 and direction_ok)
        position = locations.get(pair)
        maps[key] = {
            "run_id": run_id, "map_id": "|".join(value or "" for value in key),
            "agency": key[0], "entry_plaza": key[1], "exit_plaza": key[2],
            "provider_entry_id": pair[0], "provider_exit_id": pair[1],
            "verified": verified, "agreeing_rows": agreeing, "single_candidate_rows": total,
            "direction_checks": [{"side": side, "expected": wanted, "observed": actual, "rows": count}
                                 for (side, wanted, actual), count in heading.items()],
            "reviewed_direction_checks": [
                {"side": side, "signed_direction": wanted, "compass_quadrant": observed, "consistent": agrees, "rows": count}
                for (side, wanted, observed, agrees), count in reviewed_headings[pair].items()
            ],
            "source": reviewed[pair]["source"] if is_reviewed else "unique_time_candidates",
            "latitude": position[0] if position else None, "longitude": position[1] if position else None,
        }
    return maps, nearby_by_row
