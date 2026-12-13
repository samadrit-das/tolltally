#!/usr/bin/env python3
"""JSON stdin/stdout bridge. Rust owns MongoDB; Python only detects trips."""
from bisect import bisect_right
import json
import re
import sys
from trip_engine import clean_points, split_vehicle, point_csv, utc


def tollguru_vehicle_type(config, default_type):
    """Use a more specific TollGuru type without changing segmentation thresholds."""
    raw = str(config.get('vehicle_type') or config.get('type') or '')
    compact = re.sub(r'[^a-z0-9]', '', raw.lower())
    explicit = re.fullmatch(r'([2-9])axles?(truck|auto|bus|motorcycle|dualtire|rv|ev)', compact)
    provider_suffix = {
        'truck': 'Truck', 'auto': 'Auto', 'bus': 'Bus', 'motorcycle': 'Motorcycle',
        'dualtire': 'DualTire', 'rv': 'Rv', 'ev': 'EV',
    }
    axle = config.get('axle_count') or config.get('axles') or config.get('number_of_axles')
    if explicit:
        count, kind = explicit.groups()
        return f'{count}Axles{provider_suffix[kind]}'
    if default_type.endswith('Truck') and str(axle) in '23456789' and len(str(axle)) == 1:
        return f'{axle}AxlesTruck'
    return default_type


def main():
    payload = json.load(sys.stdin)
    vehicle_id = str(payload['vehicle_id'])
    config = payload['vehicle_config']
    raw = payload['points']
    protected = [
        (utc(row['start']), utc(row['end']))
        for row in payload.get('protected_intervals', [])
    ]
    points, cleaning = clean_points(raw, vehicle_id)
    result = split_vehicle(points, vehicle_id, config, protected,
                           min_trip_km=float(payload.get('min_trip_km', 1.0)))
    provider_type = tollguru_vehicle_type(config, result['tollguru_type'])
    trips = []
    # Attribute cleaning issues to the trip whose time window contains the raw point.
    starts = [utc(trip['start']) for trip in result['trips']]
    ends = [utc(trip['end']) for trip in result['trips']]
    raw_by_trip = [[] for _ in starts]
    for row in raw:
        try:
            instant = utc(row['timestamp'])
        except (ValueError, TypeError, KeyError):
            continue
        index = bisect_right(starts, instant) - 1
        if index >= 0 and instant <= ends[index]:
            raw_by_trip[index].append(row)
    gap_counts = [0] * len(starts)
    for warning in result['warnings']:
        index = bisect_right(starts, utc(warning['start'])) - 1
        if index >= 0 and utc(warning['end']) <= ends[index]:
            gap_counts[index] += 1
    for i, trip in enumerate(result['trips'], 1):
        metadata = {k: v for k, v in trip.items() if k != 'points'}
        metadata['trip_number'] = i
        _, quality = clean_points(raw_by_trip[i - 1], vehicle_id)
        metadata['gps_quality'] = {**quality, 'gap_count': gap_counts[i - 1]}
        metadata['tollguru_type'] = provider_type
        # The CSV is stored for TollGuru in a subsequent step. Nothing is sent here.
        metadata['gps_csv'] = point_csv(trip['points'])
        trips.append(metadata)
    skipped = [{k: v for k, v in trip.items() if k != 'points'}
               for trip in result['skipped']]
    output = {
        'vehicle_id': vehicle_id,
        'vehicle_class': result['class'],
        'tollguru_type': provider_type,
        'threshold_minutes': result['threshold_minutes'],
        'threshold_source': result['threshold_source'],
        'cleaning': cleaning,
        'total_clean_points': result['total_clean_points'],
        'stop_count': result['stop_count'],
        'protected_splits_avoided': result['protected_splits_avoided'],
        'warnings': result['warnings'],
        'trip_count': len(trips),
        'trips': trips,
        'skipped': skipped,
    }
    print(json.dumps(output, separators=(',', ':'), default=str))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'trip_bridge failed: {exc}', file=sys.stderr)
        sys.exit(1)
