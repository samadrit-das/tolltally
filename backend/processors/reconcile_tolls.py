#!/usr/bin/env python3
"""Compare trip exports and local processing evidence without contacting TollGuru or MongoDB."""

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo


def instant(value, local_zone="UTC"):
    value = value.strip()
    if value.isdecimal():
        scale = 1000 if len(value) >= 13 else 1
        return datetime.fromtimestamp(int(value) / scale, timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        zone = timezone.utc if local_zone == "UTC" else ZoneInfo(local_zone)
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(timezone.utc)


def amount(value):
    try:
        result = Decimal(str(value))
        return result.quantize(Decimal("0.01")) if result.is_finite() else None
    except InvalidOperation:
        return None


def rows(path):
    if path:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            yield from csv.DictReader(handle)


def export_trips(path, reference=False):
    id_key, vehicle_key, start_key, end_key = (
        ("Trip ID", "Unit ID", "Trip start time", "Trip end time") if reference
        else ("trip_id", "vehicle_id", "start_time", "end_time")
    )
    zone = "America/Chicago" if reference else "UTC"
    result = []
    for row in rows(path):
        start, end = instant(row[start_key], zone), instant(row[end_key], zone)
        if end < start:
            raise ValueError(f"Trip ends before it starts: {row[id_key]}")
        result.append(dict(row, id=row[id_key], vehicle=row[vehicle_key], start=start, end=end))
    return result


def overlaps(first, second):
    return first["start"] <= second["end"] and second["start"] <= first["end"]


def imported_gps(path, vehicles):
    points = defaultdict(list)
    for row in rows(path):
        if (row["vehicle_id"] in vehicles and row["kind"] == "record"
                and row["status"] in {"inserted", "updated", "already_present", "existing"}
                and row["timestamp"]):
            points[row["vehicle_id"]].append(instant(row["timestamp"]))
    for times in points.values():
        times.sort()
    return points


def logged_requests(path, vehicles):
    evidence = {}
    if not path:
        return evidence
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not any(vehicle in line for vehicle in vehicles):
                continue
            try:
                log = json.loads(line)
                if log["event"] != "tollguru_failure":
                    continue
                details = log["details"]
                summary = details["summary"]
                trip_id = summary["trip_id"]
                vehicle = trip_id.split("_", 1)[0]
                if vehicle not in vehicles:
                    continue
                request = details["request"]
                points = list(csv.DictReader(io.StringIO(request["body"])))
                response = json.loads(details["response"]["body"])
                route = response.get("route") or {}
                evidence[trip_id] = {
                    "vehicle": vehicle, "start": instant(points[0]["timestamp"]),
                    "end": instant(points[-1]["timestamp"]), "count": len(points),
                    "class": request["query"]["vehicle"]["type"], "http": summary.get("http_status"),
                    "error": summary.get("message", ""), "tag": amount(route.get("costs", {}).get("tag")),
                    "minimum": amount(route.get("costs", {}).get("minimumTollCost")),
                    "events": len(route.get("tolls") or []),
                }
            except (KeyError, ValueError, IndexError, TypeError, AttributeError):
                continue
    return evidence


def match_groups(reference, application):
    """Keep connected overlap groups so a long app trip is counted only once."""
    by_vehicle = defaultdict(list)
    for trip in application:
        by_vehicle[trip["vehicle"]].append(trip)
    links = {trip["id"]: [other for other in by_vehicle[trip["vehicle"]] if overlaps(trip, other)]
             for trip in reference}
    ref_by_app = defaultdict(list)
    for trip in reference:
        for other in links[trip["id"]]:
            ref_by_app[other["id"]].append(trip)
    groups, visited = {}, set()
    for trip in reference:
        if trip["id"] in visited:
            continue
        pending, ref_group, app_group = [trip], [], {}
        while pending:
            member = pending.pop()
            if member["id"] in visited:
                continue
            visited.add(member["id"])
            ref_group.append(member)
            for other in links[member["id"]]:
                if other["id"] not in app_group:
                    app_group[other["id"]] = other
                    pending.extend(ref_by_app[other["id"]])
        group_id = min(item["id"] for item in ref_group)
        for member in ref_group:
            groups[member["id"]] = (group_id, ref_group, list(app_group.values()))
    return links, groups


def mongo_evidence(path):
    if not path:
        return {}, []
    evidence, mismatches = {}, []
    for database in json.loads(path.read_text(encoding="utf-8-sig")):
        responses = {(row["trip_id"], row.get("request_hash")): row for row in database["responses"]}
        counts = {row["_id"]: row for row in database["canonical_counts"]}
        mismatches.extend(database["historical_mismatches"])
        for row in database["trips"]:
            if not isinstance(row.get("start_time"), str) or not isinstance(row.get("end_time"), str):
                continue
            key = (row["trip_id"], row.get("request_hash"))
            evidence[row["trip_id"]] = dict(row, start=instant(row["start_time"]),
                end=instant(row["end_time"]), response=responses.get(key), events=counts.get(row["trip_id"]))
    return evidence, mismatches


def matched_minimum(trip, evidence):
    explicit = amount(trip.get("comparable_minimum_toll"))
    if explicit is not None:
        return explicit
    saved = evidence.get(trip["id"])
    if not saved or saved["status"] != "completed" or not saved["response"]:
        return None
    if (saved["start"] != trip["start"] or saved["end"] != trip["end"] or saved.get("currency") != trip.get("currency")
            or amount(saved.get("toll_cost")) != amount(trip.get("toll_cost"))):
        return None
    route = saved["response"].get("route") or {}
    if route.get("event_count") == 0 and route.get("has_tolls") is False:
        return Decimal(0)
    return amount(route.get("minimum"))


def reconciliation(reference, application, gps, job, logs, mongo, segmentation, reference_currency):
    links, groups = match_groups(reference, application)
    discrepancies, covered, comparable_differences, reported = [], 0, [], set()
    for trip in reference:
        vehicle, trip_id = trip["vehicle"], trip["id"]
        group_id, ref_group, app_group = groups[trip_id]
        direct = links[trip_id]
        times = gps.get(vehicle, [])
        count = bisect_right(times, trip["end"]) - bisect_left(times, trip["start"])
        covered += count > 0
        matched_logs = {key: value for key, value in logs.items() if value["vehicle"] == vehicle and overlaps(trip, value)}
        failure = any(row["http"] == 200 and "no usable charge" in row["error"] and row["tag"] is not None for row in matched_logs.values())
        reference_class = trip.get("Vehicle type", "")
        classes = [item.get("priced_vehicle_type") or mongo.get(item["id"], {}).get("priced_vehicle_type") for item in direct]
        class_mismatch = any(kind and kind != reference_class for kind in classes)
        currencies = {item.get("currency") for item in app_group if item.get("currency")}
        comparable = [matched_minimum(item, mongo) for item in app_group]
        legacy = [amount(item.get("toll_cost")) for item in app_group]
        same_currency = currencies == {reference_currency}
        group_minimum = sum((amount(item["Min toll"]) or Decimal(0) for item in ref_group), Decimal(0))
        comparable_total = sum(comparable, Decimal(0)) if comparable and None not in comparable and same_currency else None
        pricing_basis = "provider_minimum" if comparable_total is not None else "unverified_legacy_basis"
        group_first = group_id not in reported
        reported.add(group_id)
        difference = comparable_total - group_minimum if group_first and comparable_total is not None else None
        if difference is not None:
            comparable_differences.append(difference)
        causes = []
        if failure:
            causes.append("missing persistence (confirmed price normalization rejection on overlapping request)")
        if class_mismatch:
            causes.append("vehicle-class mismatch (exported priced class differs from reference)")
        if direct and (len(ref_group) > 1 or any(item["start"] != trip["start"] or item["end"] != trip["end"] for item in direct)):
            causes.append("different trip definition (overlapping windows)")
        if currencies and not same_currency:
            causes.append("currency mismatch")
        if direct and comparable_total is None:
            causes.append("pricing basis unverified")
        if not direct and not failure:
            causes.append("unknown or unverified")
        if not count and times:
            causes.append("no accepted GPS in this window in supplied import report")
        evidence = [f"{count} accepted GPS timestamps in window" if times else "GPS import coverage unverified"]
        if trip_id in segmentation:
            replay = segmentation[trip_id]
            evidence.append(f"raw Parquet replay: {replay['gps_observations']} clean GPS points, "
                            f"{replay['trip_overlaps']['current']} detected trip overlaps, "
                            f"{sum(replay['current_skipped_reasons'].values())} skipped segment overlaps")
        for item, priced_class in zip(direct, classes):
            status = job.get(item["id"], {}).get("status", "not in supplied processing report")
            evidence.append(f"{item['id']} processing report: {status}; priced class {priced_class or 'unverified'}")
        for key, item in mongo.items():
            if item["vehicle_id"] != vehicle or not overlaps(trip, item):
                continue
            route = (item.get("response") or {}).get("route") or {}
            canonical = (item.get("events") or {}).get("canonical", 0)
            evidence.append(f"MongoDB {key}: {item['status']}, active events {canonical}, archived provider events "
                            f"{route.get('event_count')}, min {route.get('minimum')}, open ticket events {route.get('open_ticket_events')}")
        for key, item in matched_logs.items():
            evidence.append(f"logged {key}: {item['count']} GPS points, {item['class']}, HTTP {item['http']}, "
                            f"{item['events']} events, tag {item['tag']}, min {item['minimum']}; {item['error']}")
        discrepancies.append({
            "vehicle_id": vehicle, "reference_trip_id": trip_id,
            "reference_start_utc": trip["start"].isoformat(), "reference_end_utc": trip["end"].isoformat(),
            "matched_application_trip_ids": "; ".join(item["id"] for item in direct),
            "reference_minimum_toll": trip["Min toll"], "reference_minimum_plus_express_toll": trip["Min toll + express lane toll"],
            "match_group": group_id, "reference_group_minimum": group_minimum if group_first else None,
            "application_comparable_toll": comparable_total if group_first else None,
            "application_legacy_group_toll": sum(legacy, Decimal(0)) if group_first and legacy and None not in legacy and same_currency else None,
            "difference_application_minus_reference": difference,
            "matching_status": "temporal overlap only" if direct else "no overlap in completed trip export",
            "gps_observations_in_window": count if times else None,
            "application_currencies": "; ".join(sorted(currencies)), "pricing_basis": pricing_basis,
            "root_cause_or_hypothesis": "; ".join(causes), "evidence": "; ".join(evidence),
            "required_action": "Inspect archived response and rerun only the canonical affected trip" if failure else
                "Verify archived request, canonical toll events and ticket entry/exit evidence",
        })
    return discrepancies, covered, comparable_differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--application", required=True, type=Path)
    parser.add_argument("--reference-currency", required=True, help="Currency assumed for unlabelled reference amounts")
    parser.add_argument("--gps-import-report", type=Path)
    parser.add_argument("--processing-report", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--mongo-audit", type=Path, help="Read-only local MongoDB audit projection")
    parser.add_argument("--segmentation-audit", type=Path, help="Optional raw-GPS replay findings")
    parser.add_argument("--output", type=Path, default=Path("results/toll_accuracy_reconciliation.csv"))
    args = parser.parse_args()
    reference, application = export_trips(args.reference, True), export_trips(args.application)
    if not reference:
        parser.error("The reference export has no trip rows")
    ref_vehicles = {trip["vehicle"] for trip in reference}
    app_vehicles = {trip["vehicle"] for trip in application}
    currency = args.reference_currency.upper()
    gps = imported_gps(args.gps_import_report, ref_vehicles)
    logged = logged_requests(args.log, ref_vehicles)
    processed = {row["trip_id"]: row for row in rows(args.processing_report) if row["trip_id"]}
    mongo, class_mismatches = mongo_evidence(args.mongo_audit)
    replay = json.loads(args.segmentation_audit.read_text(encoding="utf-8-sig")) if args.segmentation_audit else []
    segmentation = {window["reference_trip_id"]: window for vehicle in replay for window in vehicle["reference_windows"]}
    results, covered, comparable = reconciliation(reference, application, gps, processed, logged, mongo, segmentation, currency)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    daily = defaultdict(lambda: [Decimal(0), Decimal(0)])
    per_vehicle = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for index, trips, field in [(0, reference, "Min toll"), (1, application, "toll_cost")]:
        for trip in trips:
            cost = amount(trip.get(field))
            if cost is None or (index == 1 and trip.get("currency") != currency):
                continue
            daily[(trip["vehicle"], trip["start"].date().isoformat())][index] += cost
            per_vehicle[trip["vehicle"]][index] += cost
    ref_total = sum((amount(trip["Min toll"]) or Decimal(0) for trip in reference), Decimal(0))
    app_total = sum((amount(trip.get("toll_cost")) or Decimal(0) for trip in application if trip.get("currency") == currency), Decimal(0))
    metrics = {
        "reference_currency_assumption": currency, "reference_trip_rows": len(reference), "application_trip_rows": len(application),
        "reference_minimum": ref_total, "historical_application_total": app_total,
        "reference_minimum_with_express": sum((amount(trip["Min toll + express lane toll"]) or Decimal(0) for trip in reference), Decimal(0)),
        "historical_application_minus_reference_not_like_for_like": app_total - ref_total,
        "historical_absolute_per_vehicle_dollar_error_not_like_for_like": sum(abs(app - ref) for ref, app in per_vehicle.values()),
        "reference_vehicles": len(ref_vehicles), "application_vehicles": len(app_vehicles),
        "reference_vehicles_in_application": len(ref_vehicles & app_vehicles),
        "reference_vehicles_with_equal_historical_totals": sum(per_vehicle[v][0] == per_vehicle[v][1] for v in ref_vehicles),
        "reference_windows_with_accepted_gps": covered if args.gps_import_report else None,
        "reference_windows_with_application_overlap": sum(bool(row["matched_application_trip_ids"]) for row in results),
        "comparable_overlap_groups": len(comparable),
        "absolute_dollar_error_comparable_groups_only": sum(map(abs, comparable)) if comparable else None,
        "reference_toll_event_recall": None, "toll_event_precision": None,
        "mongo_audited_priority_trips": len(mongo),
        "mongo_priced_vehicle_class_mismatches": len(class_mismatches) if args.mongo_audit else None,
        "priority_windows_with_raw_gps_and_detected_trip": sum(row["gps_observations"] > 0 and row["trip_overlaps"]["current"] > 0
                                                            for row in segmentation.values()) if segmentation else None,
        "event_metrics_note": "The supplied trip exports have no reference event identifiers or event timestamps.",
        "application_pricing_basis_unverified_windows": sum(row["pricing_basis"] == "unverified_legacy_basis" and bool(row["matched_application_trip_ids"]) for row in results),
        "application_trip_rows_other_currencies": sum(trip.get("currency") not in {currency, None, ""} for trip in application),
        "daily_by_vehicle_utc_trip_start": [{"vehicle_id": v, "date": day, "reference_minimum": ref,
            "historical_application_total": app, "difference": app - ref}
            for (v, day), (ref, app) in sorted(daily.items())],
    }
    args.output.with_suffix(".json").write_text(json.dumps(metrics, indent=2, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
