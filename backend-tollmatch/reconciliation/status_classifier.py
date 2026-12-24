from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from math import asin, cos, radians, sin, sqrt
import re

from ingestion.identifiers import identifier
from ingestion.verification import direction, load_evidence, plaza_key
from reconciliation.assignment import unambiguous_assignments


MISMATCH_STATUSES = frozenset(("Duplicate", "Misread", "Max Toll", "Unmatched", "Unassigned"))
GPS_WINDOW_SECONDS = 300
GPS_RADIUS_METERS = 300


def timestamp(value):
    if not value:
        return None
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def money(value):
    if isinstance(value, dict):
        value = value.get("value", value.get("amount"))
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def delta(status, billed, calculated):
    if status in ("Matched", "Max Toll", "Unmatched"):
        return billed - calculated if billed is not None and calculated is not None else None
    if status in ("Duplicate", "Misread"):
        return billed
    return None


def words(value):
    tokens = re.findall(r"[a-z0-9]+", str(value or "").casefold())
    return tuple(tokens) if tokens not in ([], ["nan"], ["none"], ["null"], ["unknown"]) else ()


def plaza_agrees(invoice_names, event_names):
    invoice_labels = {words(value) for value in invoice_names if any(char.isalpha() for char in str(value or ""))}
    provider_labels = {words(value) for value in event_names}
    return bool((invoice_labels & provider_labels) - {()})


def plaza_evidence(invoice, side, plazas):
    code = invoice.get(f"{side}_plaza")
    location = invoice.get(f"{side}_location_name")
    travel = invoice.get(f"{side}_direction")
    key = plaza_key(invoice.get("agency"), code, travel)
    primary_direction = direction(travel, code)
    code_direction = direction(None, code)
    secondary_direction = direction(None, location) if location and " " not in location else ""
    mapped = plazas.get(key)
    if primary_direction and any(value and value != primary_direction for value in (secondary_direction, code_direction)):
        return None, "plaza_direction_conflict"
    if mapped and not mapped.get("verified"):
        return None, "plaza_unmapped"
    return mapped, None


def has_plaza(invoice, side):
    return words(invoice.get(f"{side}_plaza")) or words(invoice.get(f"{side}_location_name"))


def billed_side(invoice):
    return "exit" if has_plaza(invoice, "exit") else "entry"


def endpoints(invoice, event, plazas):
    raw = event.get("raw") or {}
    agencies = raw.get("tollAgencyAbbr") or []
    if isinstance(agencies, str):
        agencies = [agencies]
    agency = words(invoice.get("agency"))
    event_agencies = {words(value) for value in [event.get("agency"), *agencies]} - {()}
    if agency and event_agencies and agency not in event_agencies:
        if not (agency == ("hctra",) and ("txtag",) in event_agencies):
            return 0
    end = billed_side(invoice)
    sides = [end]
    if event.get("distance_based") and end == "exit" and has_plaza(invoice, "entry"):
        sides.append("entry")
    scores = []
    for side in sides:
        mapped, issue = plaza_evidence(invoice, side, plazas)
        if issue:
            return 0
        if event.get("distance_based"):
            leg = "entry" if side != end else "exit"
            endpoint = raw.get(leg) or raw.get("start" if leg == "entry" else "end") or {}
            names = [event.get(f"{leg}_plaza"), endpoint.get("name")]
            provider_id = endpoint.get("id") or endpoint.get("tollId") or endpoint.get("plazaId")
        else:
            names = [event.get("plaza_name"), raw.get("name")]
            provider_id = event.get("plaza_id") or raw.get("id") or raw.get("tollId")
        if mapped:
            if identifier(provider_id) != identifier(mapped["provider_toll_id"]):
                return 0
            scores.append(2)
        elif not invoice.get(f"{side}_direction") and not direction(None, invoice.get(f"{side}_plaza")) and plaza_agrees(
            [invoice.get(f"{side}_plaza"), invoice.get(f"{side}_location_name")], names
        ):
            scores.append(1)
        else:
            return 0
    return min(scores)


def entry_time_agrees(invoice, event, trip_start, trip_end, tolerance):
    if not event.get("distance_based"):
        return True
    if invoice.get("invalid_entry_time"):
        return False
    stamp = timestamp(invoice.get("toll_entry_timestamp"))
    if not stamp:
        return True
    raw = event.get("raw") or {}
    entry = raw.get("start") or raw.get("entry") or {}
    arrival = entry.get("arrival") or {}
    observed = timestamp(entry.get("timestamp_formatted") or entry.get("timestamp") or entry.get("time")
                         or entry.get("arrivalTime") or (arrival.get("time") if isinstance(arrival, dict) else None))
    end = timestamp(invoice.get("toll_timestamp"))
    return observed is not None and trip_start <= stamp <= min(trip_end, end) and abs((stamp-observed).total_seconds()) <= tolerance


def event_rates(event):
    raw = event.get("raw") or {}
    tag = money(raw.get("tagCost"))
    if tag is None:
        tag = money(raw.get("tagPriCost"))
    return tag, money(raw.get("licensePlateCost"))


def comparison_rate(event):
    tag, _ = event_rates(event)
    return tag, "tag"


def plaza_coordinates(event):
    raw = event.get("raw") or {}
    location = (raw.get("end") or raw.get("exit") or {}) if event.get("distance_based") else raw
    return coordinates(location)


def coordinates(row):
    try:
        lat = float(row.get("latitude", row.get("lat")))
        lon = float(row.get("longitude", row.get("lng")))
    except (TypeError, ValueError):
        return None
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0) else None


def plaza_distance(point, plaza):
    lat, lon = map(radians, point)
    plat, plon = map(radians, plaza)
    h = sin((plat-lat)/2)**2 + cos(lat)*cos(plat)*sin((plon-lon)/2)**2
    return 12742000 * asin(sqrt(min(1, h)))


def apply_gps_evidence(event, points):
    stamp = timestamp(event.get("timestamp"))
    plaza = plaza_coordinates(event)
    if not stamp or not plaza:
        return
    for point in points:
        observed = timestamp(point.get("timestamp"))
        position = coordinates(point)
        if observed and position and abs((observed-stamp).total_seconds()) <= GPS_WINDOW_SECONDS:
            distance = plaza_distance(position, plaza)
            if event.get("gps_distance_meters") is None or distance < event["gps_distance_meters"]:
                event["gps_distance_meters"] = distance
                event["gps_confirmed"] = distance <= GPS_RADIUS_METERS


def build_reconcile_index(events, trips, gaps=()):
    trips_by_unit, events_by_unit, gaps_by_unit = defaultdict(list), defaultdict(list), defaultdict(list)
    by_trip = {}
    for trip in trips:
        start, end = timestamp(trip.get("start")), timestamp(trip.get("end"))
        if start and end:
            bounds = (start, end, trip)
            trips_by_unit[identifier(trip.get("vehicle_id"))].append(bounds)
            by_trip[trip.get("trip_id")] = bounds
    for event in events:
        stamp = timestamp(event.get("timestamp"))
        bounds = by_trip.get(event.get("trip_id"))
        unit = identifier(event.get("unit_id"))
        if stamp and bounds and bounds[0] <= stamp <= bounds[1] and identifier(bounds[2].get("vehicle_id")) == unit:
            events_by_unit[unit].append((stamp, bounds, event))
    for gap in gaps:
        start, end = timestamp(gap.get("previous_timestamp")), timestamp(gap.get("next_timestamp"))
        if start and end:
            gaps_by_unit[identifier(gap.get("unit_id"))].append((start, end))
    return trips_by_unit, events_by_unit, gaps_by_unit


def invoice_gps(invoice, points, plazas):
    stamp = timestamp(invoice["toll_timestamp"])
    nearby = [(observed, position) for p in points.get(invoice["unit"], ())
              if (observed := timestamp(p.get("timestamp"))) and (position := coordinates(p))
              and abs((stamp-observed).total_seconds()) <= GPS_WINDOW_SECONDS]
    mapped, issue = plaza_evidence(invoice, billed_side(invoice), plazas)
    location = coordinates(mapped or {})
    distances = [(plaza_distance(position, location), (observed-stamp).total_seconds())
                 for observed, position in nearby] if location else []
    clearly_away = (any(offset < 0 for _, offset in distances)
                    and any(offset > 0 for _, offset in distances)
                    and all(distance > GPS_RADIUS_METERS + abs(offset)*160000/3600
                            for distance, offset in distances))
    return nearby, mapped, issue, clearly_away, min((distance for distance, _ in distances), default=None)


def no_event_outcome(invoice, index, gps):
    unit = invoice["unit"]
    stamp = timestamp(invoice["toll_timestamp"])
    trips, _, gaps = index
    nearby, mapped, issue, _, _ = gps
    covered = any(start <= stamp <= end for start, end, _ in trips.get(unit, ()))
    if not nearby and not covered:
        return "No GPS", "no-gps", "no_gps_at_time", "No saved trip or nearby source GPS for this unit and transaction time"
    if not nearby and any(start < stamp < end for start, end in gaps.get(unit, ())):
        return "No GPS", "no-gps", "gps_gap", "A recorded gap covers the transaction and no source GPS corroborates it"
    if not covered:
        return "Review", "review", "gps_outside_trip", "Source GPS exists near the invoice time outside a saved trip"
    if issue:
        return "Review", "review", issue, "The invoice plaza or direction needs a verified mapping"
    if not mapped and any(plaza_key(invoice.get("agency"), invoice.get(f"{side}_plaza"))
                          for side in ("entry", "exit") if has_plaza(invoice, side)):
        return "Review", "review", "plaza_unmapped", "No verified plaza mapping or exact name supports a candidate"
    return "Review", "review", "no_candidate", "No calculated toll corroborates the invoice passage"


def price_outcome(invoice, event, trip, seconds):
    rate, basis = comparison_rate(event)
    billed = money(invoice.get("amount"))
    gps = event.get("gps_confirmed") and seconds <= GPS_WINDOW_SECONDS
    if billed is None:
        return "Review", "review", "invalid_billed_amount", "The invoice amount is unavailable", None, rate
    if rate is None:
        return "Review", "review", "reference_rate_missing", "The calculated toll has no tag reference rate", None, rate
    if trip.get("vehicle_type_source") in (None, "default", "invoice_class"):
        return "Review", "review", "default_class", "The saved reference rate uses an unverified vehicle class", None, rate
    if billed == rate:
        return "Matched", "gps-rate" if gps else "rate", "rate_agrees", "Plaza, time and tag rate agree", rate, rate
    return "Unmatched", "unmatched", "rate_differs", "The billed amount differs from the reference tag rate", rate, rate


def gather_candidates(invoice, index, tolerance, plazas):
    stamp = timestamp(invoice["toll_timestamp"])
    candidates = {}
    for event_time, (start, end, trip), event in index[1].get(invoice["unit"], ()):
        seconds = abs((event_time-stamp).total_seconds())
        if not start <= stamp <= end or seconds > tolerance:
            continue
        strength = endpoints(invoice, event, plazas)
        if not strength or not entry_time_agrees(invoice, event, start, end, tolerance):
            continue
        if event.get("gps_distance_meters") is None and not event.get("gps_confirmed"):
            apply_gps_evidence(event, trip.get("gps_points", ()))
        candidates[event["event_id"]] = (event, trip, seconds, strength)
    return candidates


def trip_candidate_event_ids(invoices, index, window_minutes, plazas):
    return {event_id for invoice in invoices
            if identifier(invoice.get("unit")) and timestamp(invoice.get("toll_timestamp"))
            for event_id in gather_candidates(invoice, index, window_minutes*60, plazas)}


def duplicate_groups(invoices, candidates):
    groups = defaultdict(list)
    for i, options in candidates.items():
        if len(options) != 1:
            continue
        event_id, (event, _, seconds, _) = next(iter(options.items()))
        if not event.get("gps_confirmed") or seconds > 60:
            continue
        invoice = invoices[i]
        amount = money(invoice.get("amount"))
        if amount is None or amount <= 0:
            continue
        key = (event_id, timestamp(invoice["toll_timestamp"]), amount,
               words(invoice.get("agency")), words(invoice.get("entry_plaza")), words(invoice.get("exit_plaza")))
        groups[key].append(i)
    duplicate = {}
    for indices in groups.values():
        if len(indices) < 2 or len({invoices[i]["transaction_id"] for i in indices}) != len(indices):
            continue
        first, *rest = sorted(indices, key=lambda i: invoices[i]["transaction_id"])
        duplicate.update((i, first) for i in rest)
    return duplicate


def reconcile(invoices, events, trips, gaps, run_id, window_minutes=30,
              progress=None, *, evidence=None, gps_points=None):
    plazas, _, _ = evidence if evidence is not None else load_evidence()
    points = gps_points or {}
    index = build_reconcile_index(events, trips, gaps)
    invoices = [dict(invoice, unit=identifier(invoice.get("unit"))) for invoice in invoices]
    results, candidates, raw_distances = {}, {}, {}
    tolerance = window_minutes * 60
    for i, inv in enumerate(invoices):
        billed = money(inv.get("amount"))
        if billed is not None and billed < 0:
            results[i] = ("Refund", "refund", "invoice_credit", "Invoice credit")
        elif not inv["unit"]:
            results[i] = ("Unassigned", "unassigned", "unit_missing", "Invoice has no usable unit")
        elif not timestamp(inv.get("toll_timestamp")):
            results[i] = ("Review", "review", "invoice_time_missing", "Invoice transaction time is missing or unresolved")
        else:
            gps = invoice_gps(inv, points, plazas)
            if gps[4] is not None:
                raw_distances[i] = gps[4]
            if gps[3]:
                results[i] = ("Misread", "misread", "gps_away_from_plaza",
                              "GPS observations rule out the mapped plaza at the billed time")
                continue
            options = gather_candidates(inv, index, tolerance, plazas)
            if options:
                candidates[i] = options
            else:
                results[i] = no_event_outcome(inv, index, gps)

    duplicates = duplicate_groups(invoices, candidates)
    costs = {}
    for i, options in candidates.items():
        if i in duplicates:
            continue
        costs[i] = {}
        for event_id, (event, _, seconds, strength) in options.items():
            distance = event.get("gps_distance_meters")
            # GPS availability and verified identity precede rounded time and distance.
            proximity = min(50000, int(distance//10)) if distance is not None else 50001
            costs[i][event_id] = ((2-strength)*4 + (not event.get("gps_confirmed"))) * 10**9 + int(seconds//5)*50002 + proximity
    links, ambiguous = unambiguous_assignments(costs)
    out = []
    for i, inv in enumerate(invoices):
        event = trip = seconds = expected = calculated = candidate = duplicate_of = None
        strength = 0
        if i in links:
            event, trip, seconds, strength = candidates[i][links[i]]
            status, kind, reason_code, reason, calculated, expected = price_outcome(inv, event, trip, seconds)
        elif i in duplicates and duplicates[i] in links:
            duplicate_of = invoices[duplicates[i]]["transaction_id"]
            candidate, trip, seconds, strength = candidates[i][links[duplicates[i]]]
            status, kind, reason_code, reason = ("Duplicate", "duplicate", "duplicate_passage",
                                                "A separate invoice row repeats this GPS-confirmed charge")
        elif i in results:
            status, kind, reason_code, reason = results[i]
        else:
            reason_code = "ambiguous_event" if i in ambiguous or i in duplicates else "event_assigned_elsewhere"
            status, kind, reason = "Review", "review", "No unique assignment is established for this passage"

        observed = event or candidate
        tag_rate, plate_rate = event_rates(observed) if observed else (None, None)
        out.append({
            "run_id": run_id, "record_id": inv["record_id"], "source_index": inv["source_index"],
            "transaction_id": inv["transaction_id"], "unit_id": inv["unit"], "tag_no": inv.get("tag_no"),
            "agency": inv.get("agency"), "toll_timestamp": inv.get("toll_timestamp"), "posting_date": inv.get("posting_date"),
            "billed_amount": inv.get("amount"), "calculated_amount": calculated, "expected_rate": expected,
            "delta": delta(status, money(inv.get("amount")), calculated), "status": status, "match_type": kind,
            "invoice_payment_method": inv.get("invoice_payment_method"), "tag_rate": tag_rate, "plate_rate": plate_rate,
            "default_vehicle_class": bool(trip and trip.get("vehicle_type_source") in (None, "default")),
            "vehicle_type_source": trip.get("vehicle_type_source") if trip else None,
            "gps_confirmed": bool(observed and observed.get("gps_confirmed") and seconds <= GPS_WINDOW_SECONDS),
            "gps_distance_meters": observed.get("gps_distance_meters") if observed else raw_distances.get(i),
            "plaza_evidence": {0: None, 1: "exact_name", 2: "verified_crosswalk"}[strength],
            "matched_trip_id": trip["trip_id"] if event else None,
            "matched_toll_event_id": event["event_id"] if event else None,
            "duplicate_candidate_event_id": candidate["event_id"] if candidate else None,
            "duplicate_of_transaction_id": duplicate_of,
            "matched_plaza": observed.get("plaza_name") if observed else None,
            "match_time_difference_seconds": seconds, "match_reason_code": reason_code, "match_reason": reason,
            "entry_plaza": inv.get("entry_plaza"), "exit_plaza": inv.get("exit_plaza"),
        })
        if progress and (i+1 == len(invoices) or (i+1)%25 == 0):
            progress(i+1, len(invoices))
    used = set(links.values())
    return out, [event for event in events if event["event_id"] not in used]
