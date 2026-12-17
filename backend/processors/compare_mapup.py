#!/usr/bin/env python3
"""Compare archived MapUp and TollTally exports without network or database writes."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import hashlib
import io
import json
from math import asin, cos, radians, sin, sqrt
import os
from pathlib import Path

from reconcile_tolls import amount, export_trips, instant, overlaps, rows


PAIRS = {
    '976266029351344': ('20261201T161728Z', '20261202T115034Z'),
    '975230710420972': ('20261201T172826Z', '20261201T233157Z'),
}
PRIORITY = {*PAIRS, '991529207984758', '936995532618185', '956867243725359', '942357389492927'}


def sum_known(values):
    values = list(values)
    known = [value for value in values if value is not None]
    return (sum(known, Decimal(0)) if known else None, len(values) - len(known))


def first_amount(row, *fields):
    return next((value for field in fields if (value := amount(row.get(field))) is not None), None)


def scenarios(row):
    if row.get('toll_count') == '0':
        return (Decimal(0),) * 5
    minimum = first_amount(row, 'minimum_toll_cost', 'comparable_minimum_toll', 'route_payment_rates.minimumTollCost.amount')
    maximum = first_amount(row, 'maximum_toll_cost', 'route_payment_rates.maximumTollCost.amount')
    express = first_amount(row, 'express_lane_toll')
    nested_min = first_amount(row, 'express_lane_rates.tagCostMin')
    nested_max = first_amount(row, 'express_lane_rates.tagCostMax')
    flat = express if express == 0 or (nested_min is None and nested_max is None and row.get('route_payment_rates.expressLaneToll.amount')) else None
    express_min = nested_min if nested_min is not None else flat
    express_max = nested_max if nested_max is not None else flat
    with_min = first_amount(row, 'minimum_with_express')
    with_max = first_amount(row, 'maximum_with_express')
    if with_min is None and minimum is not None and express_min is not None:
        with_min = minimum + express_min
    if with_max is None and maximum is not None and express_max is not None:
        with_max = maximum + express_max
    return minimum, maximum, express, with_min, with_max


def active_events(snapshot, date_range):
    first, last = date_range
    trips = {row['trip_id']: row for row in snapshot.get('trips', [])
             if row['status'] == 'completed' and first <= row['date'] <= last}
    return [event for event in snapshot.get('tolls', []) if event['trip_id'] in trips
            and (active := trips[event['trip_id']].get('request_hash')) and event.get('request_hash') == active]


def provider_id(value):
    if isinstance(value, dict) and {'high', 'low'} <= value.keys():
        return str((value['high'] << 32) | (value['low'] & 0xffffffff))
    return str(value)


def compare_events(application, reference):
    """Match one-to-one by stable provider identity, currency and timestamp."""
    unused = set(range(len(reference)))
    extra = 0
    for event in application:
        if not event.get('timestamp') or event.get('provider_id') is None:
            return None, None
        observed = instant(event['timestamp'])
        candidates = []
        for index in unused:
            row = reference[index]
            if provider_id(event['provider_id']) != row['provider_id'] or event.get('currency') != row['currency']:
                continue
            seconds = abs((observed - instant(row['timestamp'])).total_seconds())
            if seconds <= 120:
                candidates.append((seconds, index))
        if candidates:
            unused.remove(min(candidates)[1])
        else:
            extra += 1
    return len(unused), extra


def points(trace):
    if '\n' not in trace:
        trace = trace.replace('\\r\\n', '\n').replace('\\n', '\n')
    result = []
    for row in csv.DictReader(io.StringIO(trace)):
        point = (instant(row['timestamp']), float(row['latitude']), float(row['longitude']))
        if not result or result[-1] != point:
            result.append(point)
    return result


def distance(left, right):
    a, b = radians(left[1]), radians(right[1])
    h = sin((b - a) / 2)**2 + cos(a) * cos(b) * sin(radians(right[2] - left[2]) / 2)**2
    return 12742 * asin(sqrt(min(h, 1)))


def request_fingerprint(parts):
    digest = hashlib.sha256()
    for part in parts:
        data = part.encode()
        digest.update(len(data).to_bytes(8, 'big'))
        digest.update(data)
    return digest.hexdigest()


def continuity(vehicle, trips, responses, cache, url):
    selected = [[trip for trip in trips if key in trip['id']] for key in PAIRS[vehicle]]
    if any(len(matches) != 1 or not matches[0].get('gps_csv') for matches in selected):
        return {'result': 'source traces unavailable or ambiguous'}
    first, second = (matches[0] for matches in selected)
    a, b = points(first['gps_csv']), points(second['gps_csv'])
    overlap = [point for point in b if point[0] <= a[-1][0]]
    exact_overlap = not overlap or a[-len(overlap):] == overlap
    suffix = b[len(overlap):]
    if not suffix:
        return {'result': 'no continuation after overlapping observations'}
    gap = (suffix[0][0] - a[-1][0]).total_seconds()
    km = distance(a[-1], suffix[0])
    joined = a + suffix
    eligible = exact_overlap and 0 < gap <= 86400 and km <= 2 and len(joined) <= 20000
    result = {'trip_ids': [first['id'], second['id']], 'gap_seconds': gap,
              'boundary_distance_km': round(km, 3), 'joined_points': len(joined), 'join_eligible': eligible}
    if not eligible or not url:
        return dict(result, result='failed ticket continuity guards' if not eligible else 'provider URL missing for offline cache test')
    def gps_time(dt):
        unit = 'seconds' if not dt.microsecond else 'milliseconds' if dt.microsecond % 1000 == 0 else 'microseconds'
        return dt.isoformat(timespec=unit).replace('+00:00', 'Z')
    def label(samples):
        return 'latitude,longitude,timestamp\n' + ''.join(f'{lat:.7f},{lon:.7f},{gps_time(t)}\n' for t, lat, lon in samples)
    kind = first.get('priced_vehicle_type') or first['tollguru_type']
    revision = first.get('toll_config_revision')
    options = [kind, url, 'osrm', 'isAsync=false'] + ([revision] if revision else [])
    key = request_fingerprint([label(joined), *options])
    result['source_cache_fingerprints_verified'] = sum(
        request_fingerprint([label(samples), *options]) == (trip.get('pricing_input_hash') or trip.get('request_hash'))
        for trip, samples in [(first, a), (second, b)]
    )
    cached = next((row for row in [*responses, *cache] if key in (row.get('request_hash'), row.get('_id'))), None)
    if cached and cached.get('costs') is not None:
        return dict(result, result='joined response present', joined_minimum=amount(cached['costs'].get('minimumTollCost')))
    return dict(result, result='exact joined provider response unavailable in supplied cache; toll recovery unverified')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', required=True, type=Path)
    parser.add_argument('--application', required=True, type=Path)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--reference-events', type=Path, help='Optional complete CSV: vehicle_id,provider_id,currency,timestamp')
    parser.add_argument('--provider-env-file', type=Path, help='Optional TOLLGURU_API_URL for exact, offline join cache lookups')
    parser.add_argument('--currency', required=True, help='Currency of the unlabelled MapUp export')
    parser.add_argument('--from', dest='first', required=True)
    parser.add_argument('--to', dest='last', required=True)
    parser.add_argument('--output', type=Path, default=Path('results/mapup_reconciliation.csv'))
    args = parser.parse_args()
    if args.first > args.last:
        parser.error('--from must be on or before --to')
    csv.field_size_limit(25_000_000)
    currency = args.currency.upper()
    selected = lambda trip: args.first <= trip['start'].date().isoformat() <= args.last
    reference = [trip for trip in export_trips(args.reference, True) if selected(trip)]
    application = [trip for trip in export_trips(args.application) if selected(trip) and trip.get('status') == 'completed']
    snapshot = json.loads(args.snapshot.read_text(encoding='utf-8-sig')) if args.snapshot else {}
    url = os.environ.get('TOLLGURU_API_URL')
    if not url and args.provider_env_file:
        url = next((line.split('=', 1)[1].strip().strip('"\'') for line in args.provider_env_file.read_text(encoding='utf-8-sig').splitlines()
                    if line.startswith('TOLLGURU_API_URL=')), None)
    events_by_vehicle = defaultdict(list)
    for event in active_events(snapshot, (args.first, args.last)):
        events_by_vehicle[event['vehicle_id']].append(event)
    reference_events = defaultdict(list)
    for event in rows(args.reference_events):
        if args.first <= instant(event['timestamp']).date().isoformat() <= args.last:
            reference_events[event['vehicle_id']].append(event)
    ref_by_vehicle, app_by_vehicle = defaultdict(list), defaultdict(list)
    for trip in reference:
        ref_by_vehicle[trip['vehicle']].append(trip)
    for trip in application:
        app_by_vehicle[trip['vehicle']].append(trip)
    result = []
    audit = {}
    for vehicle in sorted(ref_by_vehicle.keys() | app_by_vehicle.keys()):
        ref, app = ref_by_vehicle[vehicle], app_by_vehicle[vehicle]
        comparable = [trip for trip in app if trip.get('currency') == currency or (not trip.get('currency') and trip.get('toll_count') == '0')]
        values = [scenarios(trip) for trip in comparable]
        totals = [sum_known(row[index] for row in values) for index in range(5)]
        excluded = len(app) - len(comparable)
        ref_values = [sum_known(amount(trip.get(field)) for trip in ref)[0] for field in
                      ['Min toll', 'Max toll', 'Express lane toll', 'Min toll + express lane toll', 'Max toll + express lane toll']]
        events = events_by_vehicle[vehicle]
        timed = [(event, instant(event['timestamp'])) for event in events if event.get('timestamp')]
        outside = [event for event, when in timed if not any(window['start'] <= when <= window['end'] for window in ref)]
        unmatched_windows = [trip['id'] for trip in ref if not any(trip['start'] <= timestamp <= trip['end'] for _, timestamp in timed)]
        duplicate_keys = Counter((provider_id(event.get('provider_id')), when, event.get('currency'), event.get('entry_name'), event.get('exit_name'))
                                 for event, when in timed if event.get('provider_id') is not None)
        missing, extra = compare_events(events, reference_events[vehicle]) if args.reference_events and args.snapshot else (None, None)
        suspected, verified = [], []
        if outside:
            outside_total, _ = sum_known(amount(event.get('charge')) for event in outside)
            suspected.append('different reporting windows or extra priced travel')
            verified.append(f'{len(outside)} active timed events outside the supplied windows; known charges {outside_total}')
        if args.snapshot and vehicle in PRIORITY:
            for window in ref:
                charges, unknown = sum_known(amount(event.get('charge')) for event, when in timed
                                            if window['start'] <= when <= window['end'])
                if charges is not None and not unknown and charges != amount(window['Min toll']):
                    verified.append(f"window {window['id']} has {charges} in timed event charges; reference minimum {window['Min toll']}")
            if unmatched_windows:
                suspected.append('window coverage or provider event differences')
        if vehicle in PAIRS:
            audit[vehicle] = continuity(vehicle, app, snapshot.get('responses', []), snapshot.get('window_cache', []), url)
            suspected.append('ticket-road continuity under investigation')
            verified.append(audit[vehicle]['result'])
        difference = lambda index: totals[index][0] - ref_values[index] if totals[index][0] is not None and ref_values[index] is not None and not (totals[index][1] or excluded) else None
        result.append({
            'vehicle_id': vehicle, 'currency': currency, 'utc_start_date': args.first, 'utc_end_date': args.last,
            'application_minimum': totals[0][0], 'mapup_minimum': ref_values[0], 'minimum_difference': difference(0),
            'application_maximum': totals[1][0], 'mapup_maximum': ref_values[1], 'maximum_difference': difference(1),
            'application_express_lane_toll': totals[2][0], 'mapup_express_lane_toll': ref_values[2], 'express_lane_difference': difference(2),
            'application_minimum_with_express': totals[3][0], 'mapup_minimum_with_express': ref_values[3],
            'application_maximum_with_express': totals[4][0], 'mapup_maximum_with_express': ref_values[4],
            'unknown_minimum_trips': totals[0][1], 'unknown_maximum_trips': totals[1][1], 'unknown_express_trips': totals[2][1],
            'other_or_unknown_currency_trips': excluded,
            'missing_toll_events': missing if missing is not None else 'unverified',
            'extra_toll_events': extra if extra is not None else 'unverified',
            'application_events_outside_reference_windows': len(outside) if events else None,
            'outside_window_known_charges': sum_known(amount(event.get('charge')) for event in outside)[0],
            'reference_windows_without_timed_application_events': '; '.join(unmatched_windows) if args.snapshot and vehicle in PRIORITY else None,
            'overlapping_detection_windows': sum(any(overlaps(window, trip) for trip in app) for window in ref),
            'repeated_active_event_id_and_time': sum(count - 1 for count in duplicate_keys.values() if count > 1) if events else None,
            'suspected_cause': '; '.join(suspected), 'verified_cause': '; '.join(verified),
            'resolution_status': ('cache replay blocked' if vehicle in PAIRS else 'window discrepancy verified; no billing change')
                if vehicle in PRIORITY and args.snapshot else ('minimum agrees' if difference(0) == 0 else 'unverified'),
        })
    if not result:
        parser.error('No rows fall inside the chosen date range')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=result[0].keys())
        writer.writeheader()
        writer.writerows(result)
    totals = {field: sum_known(amount(row[field]) for row in result) for field in (
        'application_minimum', 'mapup_minimum', 'application_maximum', 'mapup_maximum', 'application_express_lane_toll',
        'mapup_express_lane_toll', 'application_minimum_with_express', 'mapup_minimum_with_express',
        'application_maximum_with_express', 'mapup_maximum_with_express')}
    application_coverage = {}
    scoped_scenarios = [scenarios(trip) for trip in application if trip.get('currency') == currency
                        or (not trip.get('currency') and trip.get('toll_count') == '0')]
    for index, field in enumerate(['minimum', 'maximum', 'express_lane', 'minimum_with_express', 'maximum_with_express']):
        total, unknown = sum_known(value[index] for value in scoped_scenarios)
        application_coverage[field] = {'known_subtotal': total, 'unknown_trips': unknown, 'known_trips': len(scoped_scenarios) - unknown}
    metadata = {'known_subtotals_and_vehicle_rows_without_values': totals, 'application_trips': len(application),
                'application_price_coverage': application_coverage,
                'reference_trips': len(reference), 'continuous_ticket_audit': audit,
                'dry_run': {
                    'before_stored_selected_payment_subtotal': sum_known(amount(trip.get('toll_cost')) for trip in application
                        if trip.get('currency') == currency or (not trip.get('currency') and trip.get('toll_count') == '0'))[0],
                    'after_read_only_minimum_subtotal': application_coverage['minimum']['known_subtotal'],
                    'after_read_only_maximum_subtotal': application_coverage['maximum']['known_subtotal'],
                    'new_live_fleet_total_verified': False,
                },
                'historical_records_changed': 0, 'billing_changes_eligible_after_dry_run': []}
    args.output.with_suffix('.json').write_text(json.dumps(metadata, default=str, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
