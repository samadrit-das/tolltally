from collections import defaultdict
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from math import asin, cos, radians, sin, sqrt
import re

from ingestion.identifiers import identifier
from ingestion.verification import FINDING_STATUSES, direction, load_evidence, plaza_key
from reconciliation.assignment import unambiguous_assignments


MISMATCH_STATUSES = frozenset(("Duplicate", "Misread", "Unmatched", "Unassigned", *FINDING_STATUSES.values()))
GPS_WINDOW_SECONDS = 300
GPS_RADIUS_METERS = 300
INVOICE_GPS_WINDOW_SECONDS = 900
MAP_WINDOW_SECONDS = 120
AXLE_CLASSES = ("2AxlesTruck", "3AxlesTruck", "5AxlesTruck")


def timestamp(value):
    if not value:
        return None
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def money(value):
    if isinstance(value, dict):
        value = value.get("value", value.get("amount"))
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def delta(status, billed, calculated):
    if status in ("Duplicate", "Misread"):
        return billed
    if status == "Matched" or status in MISMATCH_STATUSES:
        return billed - calculated if billed is not None and calculated is not None else None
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


def provider_agencies(event):
    raw = event.get("raw") or {}
    agencies = raw.get("tollAgencyAbbr") or []
    if isinstance(agencies, str):
        agencies = [agencies]
    return {words(value) for value in [event.get("agency"), *agencies]} - {()}


def agency_agrees(invoice, event):
    agency, event_agencies = words(invoice.get("agency")), provider_agencies(event)
    if not agency or not event_agencies:
        return True
    return agency in event_agencies or (agency == ("hctra",) and ("txtag",) in event_agencies)


def endpoints(invoice, event, plazas):
    if not agency_agrees(invoice, event):
        return 0
    raw = event.get("raw") or {}
    end = billed_side(invoice)
    if event.get("distance_based") and not (has_plaza(invoice, "entry") and has_plaza(invoice, "exit")):
        return 0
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
    if tag is None and event.get("payment_method") == "tag":
        tag = money(event.get("amount"))
    return tag, money(raw.get("licensePlateCost"))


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
                event["gps_observed_at"] = observed


def gps_confirms_invoice(event, stamp, seconds, strength):
    if not strength or not event.get("gps_confirmed") or seconds > GPS_WINDOW_SECONDS:
        return False
    observed = timestamp(event.get("gps_observed_at"))
    return abs((observed-stamp).total_seconds()) <= GPS_WINDOW_SECONDS if observed else seconds == 0


def time_slice(records, stamp, seconds):
    margin = timedelta(seconds=seconds)
    def record_time(row):
        return row[0]
    first = bisect_left(records, stamp-margin, key=record_time)
    last = bisect_right(records, stamp+margin, lo=first, key=record_time)
    return records[first:last]


def build_reconcile_index(events, trips, gaps=()):
    trips_by_unit, events_by_unit, gaps_by_unit = defaultdict(list), defaultdict(list), defaultdict(list)
    by_trip = {}
    for trip in trips:
        start, end = timestamp(trip.get("start")), timestamp(trip.get("end"))
        if start and end and start <= end:
            bounds = (start, end, trip)
            trips_by_unit[identifier(trip.get("vehicle_id"))].append(bounds)
            by_trip[trip.get("trip_id")] = bounds
    for event in events:
        stamp = timestamp(event.get("timestamp"))
        bounds = by_trip.get(event.get("trip_id"))
        unit = identifier(event.get("unit_id"))
        if stamp and bounds and bounds[0] <= stamp <= bounds[1] and identifier(bounds[2].get("vehicle_id")) == unit:
            events_by_unit[unit].append((stamp, bounds, event))
    for records in events_by_unit.values():
        records.sort(key=lambda row: row[0])
    for gap in gaps:
        start, end = timestamp(gap.get("previous_timestamp")), timestamp(gap.get("next_timestamp"))
        if start and end:
            gaps_by_unit[identifier(gap.get("unit_id"))].append((start, end))
    return trips_by_unit, events_by_unit, gaps_by_unit


def index_gps(points):
    return {identifier(unit): sorted(
        {(stamp, point) for row in rows
         if (stamp := timestamp(row.get("timestamp"))) and (point := coordinates(row))},
    ) for unit, rows in points.items()}


def invoice_gps(invoice, points, plazas, mapping=None):
    stamp = timestamp(invoice["toll_timestamp"])
    nearby = time_slice(points.get(invoice["unit"], ()), stamp, INVOICE_GPS_WINDOW_SECONDS)
    mapped, issue = plaza_evidence(invoice, billed_side(invoice), plazas)
    if mapping and mapping["verified"] and not issue == "plaza_direction_conflict":
        mapped = mapping
    location = coordinates(mapped or {})
    distance = min((plaza_distance(position, location) for _, position in nearby), default=None) if location else None
    return nearby, distance


def gather_candidates(invoice, index, tolerance, plazas, mapping=None):
    from reconciliation.plaza_mapping import pair_conflict, provider_pair

    if pair_conflict(invoice, plazas):
        return {}
    stamp = timestamp(invoice["toll_timestamp"])
    candidates = {}
    for event_time, (start, end, trip), event in time_slice(index[1].get(invoice["unit"], ()), stamp, tolerance):
        seconds = abs((event_time-stamp).total_seconds())
        if not entry_time_agrees(invoice, event, start, end, tolerance):
            continue
        if mapping and mapping["verified"]:
            pair = mapping["provider_entry_id"], mapping["provider_exit_id"]
            strength = 2 if provider_pair(event) == pair and bool(pair[0]) == bool(event.get("distance_based")) else 0
        else:
            strength = endpoints(invoice, event, plazas)
        if strength:
            candidates[event["event_id"]] = (event, trip, seconds, strength)
    return candidates


def trip_candidate_event_ids(invoices, index, window_minutes, plazas):
    return {event_id for invoice in invoices
            if identifier(invoice.get("unit")) and timestamp(invoice.get("toll_timestamp"))
            for event_id in gather_candidates(dict(invoice, unit=identifier(invoice["unit"])), index, window_minutes*60, plazas)}


def same_charge(left, right):
    tag = identifier(left.get("tag_no"))
    billed = money(left.get("amount"))
    return (tag is not None and tag == identifier(right.get("tag_no"))
            and left["transaction_id"] is not None and right["transaction_id"] is not None
            and left["transaction_id"] != right["transaction_id"]
            and billed is not None and billed == money(right.get("amount"))
            and abs((timestamp(left["toll_timestamp"])-timestamp(right["toll_timestamp"])).total_seconds()) <= 60)


def assign_passages(invoices, candidates):
    # Identical competing charges against one possible passage share one assignment.
    singles = defaultdict(list)
    for row, options in candidates.items():
        if len(options) == 1:
            singles[next(iter(options))].append(row)
    preduplicates = {}
    for event_id, rows in singles.items():
        primary = []
        ordered = sorted(rows, key=lambda row: (candidates[row][event_id][2],
                                                str(invoices[row]["transaction_id"]), invoices[row]["record_id"]))
        for row in ordered:
            original = next((owner for owner in primary if same_charge(invoices[owner], invoices[row])), None)
            if original is None:
                primary.append(row)
            else:
                preduplicates[row] = original
    costs = {row: {event_id: round(option[2]*1000) for event_id, option in options.items()}
             for row, options in candidates.items() if row not in preduplicates}
    links, ambiguous = unambiguous_assignments(costs)
    owners = {event_id: row for row, event_id in links.items()}
    duplicates = {}
    for row, options in candidates.items():
        if row in links:
            continue
        possible = [(event_id, owners[event_id]) for event_id in options
                    if event_id in owners and same_charge(invoices[owners[event_id]], invoices[row])]
        if len(possible) == 1:
            duplicates[row] = possible[0]
    return links, duplicates, ambiguous


def unique_passages(events):
    from reconciliation.plaza_mapping import endpoint_record, endpoint_time, provider_pair

    seen = set()
    unique = []
    trip_ids = defaultdict(set)
    for event in sorted(events, key=lambda event: event["event_id"]):
        entry, exit_id = provider_pair(event)
        stamp = timestamp(event.get("timestamp"))
        entry_time = endpoint_time(endpoint_record(event, "entry")) if entry else None
        physical_key = (identifier(event.get("unit_id")), entry, exit_id, entry_time, stamp)
        # Identical occurrences in different traces are duplicates. Within a single trace
        # keep each provider occurrence, even when its timestamp was rounded.
        same_occurrence = physical_key in seen and event.get("trip_id") not in trip_ids[physical_key]
        complete = physical_key[0] and exit_id and stamp and (not event.get("distance_based") or (entry and entry_time))
        if complete and same_occurrence:
            continue
        unique.append(event)
        if complete:
            seen.add(physical_key)
            trip_ids[physical_key].add(event.get("trip_id"))
    return unique


def unbilled_passages(events, used, invoices, nearby_unmapped):
    times = [stamp for invoice in invoices if (stamp := timestamp(invoice.get("toll_timestamp")))]
    start, end = (min(times), max(times)) if times else (None, None)
    agencies = {words(invoice.get("agency")) for invoice in invoices} - {()}
    remaining = []
    for event in events:
        if event["event_id"] in used:
            continue
        stamp = timestamp(event.get("timestamp"))
        known_agencies = provider_agencies(event)
        tag, _ = event_rates(event)
        if stamp and start and not start <= stamp <= end:
            reason = "outside_invoice_period"
        elif known_agencies and agencies and not (known_agencies & agencies or
                                                  ("hctra",) in agencies and ("txtag",) in known_agencies):
            reason = "agency_absent_from_invoices"
        elif (tag if tag is not None else money(event.get("amount"))) == 0:
            reason = "zero_toll"
        elif event["event_id"] in nearby_unmapped:
            reason = "unmapped_candidate_exists"
        else:
            reason = "no_invoice_found"
        remaining.append(dict(event, unbilled_reason=reason))
    if len(used) + len(remaining) != len(events):
        raise ValueError("Linked and unbilled passage counts do not reconcile")
    return remaining


def price_outcome(billed, decision, gps, verified_finding=None):
    from reconciliation.vehicle_rates import higher_class_rate

    tag, plate = decision["tag_rate"], decision["plate_rate"]
    if billed is None:
        return "Unmatched", "unmatched", "invalid_billed_amount", "Invoice amount is unavailable", "unverified", tag
    if tag is not None and billed == tag:
        return "Matched", "gps-rate" if gps else "rate", "rate_agrees", "Billed amount equals the saved tag rate", None, tag
    if plate is not None and billed == plate and tag is not None and plate > tag:
        return "Plate Overcharge", "plate-overcharge", "plate_rate_agrees", "Billed amount equals the higher plate rate", None, tag
    if higher_class_rate(billed, decision):
        return "Misclassification", "misclassification", "higher_axle_rate_agrees", "Billed amount equals a higher axle rate", None, tag
    if verified_finding:
        kind = verified_finding["finding"]
        rate = money(verified_finding.get("expected_rate"))
        return FINDING_STATUSES[kind], kind, "verified_billing_finding", f"Verified finding from {verified_finding['source']}", None, rate if rate is not None else tag
    if tag is None:
        return "Unmatched", "unmatched", "reference_rate_missing", "No tag rate is available for the selected class", "unverified", None
    if decision["class_source"] == "default":
        return "Unmatched", "unmatched", "default_class_rate_differs", "Billed amount differs from the default five-axle rate", "unverified", tag
    if billed > tag:
        return "Unmatched", "unmatched", "rate_overcharge", "Billed amount exceeds the expected tag rate", "overcharge", tag
    return "Unmatched", "unmatched", "rate_undercharge", "Billed amount is below the expected tag rate", "undercharge", tag


def reconcile(invoices, events, trips, gaps, run_id, window_minutes=30,
              progress=None, *, evidence=None, gps_points=None, alternative_pricer=None, artifacts=None,
              official_rates=None):
    from reconciliation.plaza_mapping import invoice_pair, learn_plaza_pairs, pair_conflict
    from reconciliation.vehicle_rates import class_decisions

    plazas, billing, _ = evidence if evidence is not None else load_evidence()
    combined_gps = defaultdict(list)
    for unit, records in (gps_points or {}).items():
        combined_gps[identifier(unit)].extend(records)
    for trip in trips:
        combined_gps[identifier(trip.get("vehicle_id"))].extend(trip.get("gps_points") or ())
    points = index_gps(combined_gps)
    events = unique_passages(events)
    index = build_reconcile_index(events, trips, gaps)
    invoices = [dict(invoice, unit=identifier(invoice.get("unit"))) for invoice in invoices]
    maps, nearby_by_row = learn_plaza_pairs(invoices, index, points, plazas, run_id)
    results, candidates, observations = {}, {}, {}
    tolerance = window_minutes * 60
    for i, inv in enumerate(invoices):
        billed = money(inv.get("amount"))
        if billed is not None and billed < 0:
            results[i] = ("Refund", "refund", "invoice_credit", "Invoice credit", None)
        elif not inv["unit"]:
            results[i] = ("Unassigned", "unassigned", "unit_missing", "Invoice has no usable unit", None)
        elif not timestamp(inv.get("toll_timestamp")):
            results[i] = ("Unmatched", "unmatched", "invoice_time_missing", "Transaction time is missing or unresolved", "unverified")
        else:
            mapping = maps.get(invoice_pair(inv))
            nearby, distance = invoice_gps(inv, points, plazas, mapping)
            observations[i] = nearby, distance
            conflict = pair_conflict(inv, plazas)
            options = gather_candidates(inv, index, tolerance, plazas, mapping)
            if not options and not nearby:
                results[i] = ("No GPS", "no-gps", "no_gps_at_time", "No GPS observation within 15 minutes or linked passage", None)
            elif not conflict and distance is not None and distance > 2000:
                results[i] = ("Misread", "misread", "gps_away_from_plaza", "All GPS observations within 15 minutes are over 2 km from the verified plaza", None)
            elif options:
                candidates[i] = options
            else:
                code = "plaza_direction_conflict" if conflict else "plaza_unmapped" if not mapping or not mapping["verified"] else "no_candidate"
                results[i] = ("Unmatched", "unmatched", code, "No verified toll passage was established", "unverified")

    links, duplicates, ambiguous = assign_passages(invoices, candidates)
    linked = {row: candidates[row][event_id] for row, event_id in links.items()}
    rates = alternative_pricer(linked, events) if alternative_pricer and linked else {}
    decisions = class_decisions(invoices, linked, rates)
    out = []
    for i, inv in enumerate(invoices):
        event = trip = candidate = duplicate_of = seconds = expected = None
        strength = 0
        gps = False
        decision = {}
        verified = {}
        finding = None
        billed = money(inv.get("amount"))
        mapping = maps.get(invoice_pair(inv))
        nearby, distance = observations.get(i, ((), None))
        if i in linked:
            event, trip, seconds, strength = linked[i]
            decision = decisions[i]
            stamp = timestamp(inv["toll_timestamp"])
            location = plaza_coordinates(event)
            if location:
                close = min((plaza_distance(position, location) for observed, position in nearby
                             if abs((observed-stamp).total_seconds()) <= GPS_WINDOW_SECONDS), default=None)
                distance = close if close is not None else distance
                gps = seconds <= GPS_WINDOW_SECONDS and close is not None and close <= GPS_RADIUS_METERS
            if not gps and gps_confirms_invoice(event, stamp, seconds, strength):
                gps = True
                if distance is None:
                    distance = event.get("gps_distance_meters")
            agency = identifier(inv.get("agency")) or ""
            verified = billing.get((agency.upper(), inv["transaction_id"])) or {}
            finding = verified if verified.get("verified") and verified.get("finding") in FINDING_STATUSES else None
            status, kind, reason_code, reason, subtype, expected = price_outcome(billed, decision, gps, finding)
        elif i in duplicates:
            event_id, original = duplicates[i]
            candidate, trip, seconds, strength = candidates[i][event_id]
            duplicate_of = invoices[original]["transaction_id"]
            decision = decisions[original]
            expected = decision.get("tag_rate")
            status, kind, reason_code, reason, subtype = (
                "Duplicate", "duplicate", "duplicate_passage", "Same tag, plaza and amount as a linked charge within 60 seconds", None)
        elif i in results:
            status, kind, reason_code, reason, subtype = results[i]
        else:
            reason_code = "ambiguous_event" if i in ambiguous else "event_assigned_elsewhere"
            status, kind, reason, subtype = "Unmatched", "unmatched", "No unique assignment was established", "unverified"

        observed = event or candidate
        method = (verified.get("billing_method") if verified.get("verified") else None) or inv.get("invoice_payment_method")
        official = (official_rates.compare(inv, timestamp(inv.get("toll_timestamp")), billed, decision, bool(event), method)
                    if official_rates else {})
        if not finding and official.get("official_rate_status") in ("verified_match", "verified_difference"):
            expected = official["official_rate"]
            if billed == expected:
                status, kind, reason_code, reason, subtype = (
                    "Matched", "gps-rate" if gps else "rate", "official_rate_agrees", "Invoice agrees with the published agency rate", None)
            elif billed > expected:
                status, kind, reason_code, reason, subtype = (
                    "Toll Overpaid", "overpaid", "official_rate_overcharge", "Invoice exceeds the published agency rate", "overcharge")
            else:
                status, kind, reason_code, reason, subtype = (
                    "Unmatched", "unmatched", "official_rate_undercharge", "Invoice is below the published agency rate", "undercharge")
        assumed = not method
        uncertain_plate = kind == "plate-overcharge" and (assumed or decision.get("class_source") == "default")
        disputable = status in MISMATCH_STATUSES and subtype != "unverified" and not uncertain_plate and kind != "unassigned"
        confidence = ("low" if subtype == "unverified" or kind == "no-gps" else "medium"
                      if uncertain_plate or (decision.get("class_source") == "default" and bool(event)) else "high")
        out.append({
            "official_rate_status": None, "official_rate": None, "official_rate_delta": None,
            "official_tag_rate": None, "official_plate_rate": None,
            "official_rate_class": None, "official_rate_sources": None,
            **official,
            "run_id": run_id, "record_id": inv["record_id"], "source_index": inv["source_index"],
            "transaction_id": inv["transaction_id"], "unit_id": inv["unit"], "tag_no": inv.get("tag_no"),
            "cost_center": inv.get("cost_center"),
            "agency": inv.get("agency"), "toll_timestamp": inv.get("toll_timestamp"), "posting_date": inv.get("posting_date"),
            "toll_timezone": inv.get("toll_timezone"),
            "toll_entry_timestamp": inv.get("toll_entry_timestamp"), "invalid_entry_time": inv.get("invalid_entry_time", False),
            "billed_amount": billed, "calculated_amount": expected, "expected_rate": expected,
            "delta": delta(status, billed, expected), "status": status, "match_type": kind, "subtype": subtype,
            "invoice_payment_method": method, "billing_method_assumed": assumed,
            "tag_rate": decision.get("tag_rate"), "plate_rate": decision.get("plate_rate"),
            "class_used": decision.get("class_used"), "class_source": decision.get("class_source"),
            "inferred_class": decision.get("inferred_class"), "class_vote_scope": decision.get("class_vote_scope"),
            "trip_class_votes": decision.get("trip_class_votes", {}), "unit_class_votes": decision.get("unit_class_votes", {}),
            "default_vehicle_class": decision.get("class_source") == "default",
            "vehicle_type_source": trip.get("vehicle_type_source") if trip else None,
            "gps_confirmed": gps, "gps_distance_meters": distance,
            "plaza_map_id": mapping["map_id"] if mapping else None,
            "plaza_map_unverified": bool(mapping and not mapping["verified"]),
            "plaza_evidence": {0: None, 1: "exact_name", 2: "verified_crosswalk"}[strength],
            "matched_trip_id": trip["trip_id"] if event else None,
            "matched_toll_event_id": event["event_id"] if event else None,
            "duplicate_candidate_event_id": candidate["event_id"] if candidate else None,
            "duplicate_of_transaction_id": duplicate_of,
            "matched_plaza": observed.get("plaza_name") if observed else None,
            "match_time_difference_seconds": seconds, "reason_code": reason_code, "confidence": confidence,
            "disputable": disputable, "match_reason_code": reason_code, "match_reason": reason,
            "entry_plaza": inv.get("entry_plaza"), "exit_plaza": inv.get("exit_plaza"),
            "entry_location_name": inv.get("entry_location_name"), "exit_location_name": inv.get("exit_location_name"),
            "entry_direction": inv.get("entry_direction"), "exit_direction": inv.get("exit_direction"),
        })
        if progress and (i+1 == len(invoices) or (i+1)%25 == 0):
            progress(i+1, len(invoices))

    nearby_unmapped = {event for row, options in nearby_by_row.items()
                       if out[row]["reason_code"] in ("plaza_unmapped", "plaza_direction_conflict")
                       for event in options}
    used = set(links.values())
    unbilled = unbilled_passages(events, used, invoices, nearby_unmapped)
    if len(out) != len(invoices) or any(row["status"] == "Review" for row in out):
        raise ValueError("Every invoice must have one final classification")
    if artifacts is not None:
        artifacts.update({
            "plaza_maps": list(maps.values()), "unique_passages": len(events), "linked_passages": len(used),
            "selected_rates": [{"event_id": links[i], "reconciled_tag_rate": decision["tag_rate"],
                                "reconciled_plate_rate": decision["plate_rate"], "reconciled_class": decision["class_used"],
                                "reconciled_class_source": decision["class_source"]}
                               for i, decision in decisions.items()],
        })
    return out, unbilled
