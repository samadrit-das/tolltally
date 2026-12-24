#!/usr/bin/env python3
"""JSON stdin/stdout bridge. Rust owns MongoDB; Python only detects trips."""
from bisect import bisect_left, bisect_right
import json
import sys
from trip_engine import clean_points, split_vehicle, point_csv, record_time, utc


def main():
    payload = json.load(sys.stdin)
    vehicle_id = str(payload['vehicle_id'])
    config = payload['vehicle_config']
    raw = payload['points']
    protected = [
        (utc(row['start']), utc(row['end']))
        for row in payload.get('protected_intervals', [])
    ]
    events = {}
    for event in payload.get('toll_events', []):
        time = utc(event['time'])
        events[time] = events.get(time, False) or event['ticket_entry']
    event_times = sorted(events)

    def length_stop_allowed(time):
        index = bisect_left(event_times, time)
        candidates = event_times[max(0, index - 1):index + 1]
        if not candidates:
            return True
        nearest = min(candidates, key=lambda candidate: (abs(candidate - time), not events[candidate]))
        return not events[nearest]

    points, cleaning = clean_points(raw, vehicle_id)
    result = split_vehicle(points, vehicle_id, config, protected,
                           min_trip_km=float(payload.get('min_trip_km', 1.0)),
                           recover_verified_ticket_segments=payload.get('recover_verified_ticket_segments') is True,
                           length_stop_allowed=length_stop_allowed,
                           geofences=payload.get('trip_geofences'))
    trips = []
    # Attribute cleaning issues to the trip whose time window contains the raw point.
    starts = [utc(trip['start']) for trip in result['trips']]
    ends = [utc(trip['end']) for trip in result['trips']]
    raw_by_trip = [[] for _ in starts]
    for row in raw:
        try:
            instant = record_time(row)
        except (ValueError, TypeError, LookupError, OverflowError, OSError):
            continue
        index = bisect_right(starts, instant) - 1
        if index >= 0 and instant <= ends[index]:
            raw_by_trip[index].append(row)
    gap_counts = [0] * len(starts)
    for warning in result['warnings']:
        if warning['type'] != 'gps_gap':
            continue
        index = bisect_right(starts, utc(warning['start'])) - 1
        if index >= 0 and utc(warning['end']) <= ends[index]:
            gap_counts[index] += 1
    for i, trip in enumerate(result['trips'], 1):
        metadata = {k: v for k, v in trip.items() if k != 'points'}
        metadata['trip_number'] = i
        _, quality = clean_points(raw_by_trip[i - 1], vehicle_id)
        metadata['gps_quality'] = {**quality, 'gap_count': gap_counts[i - 1]}
        # The CSV is stored for TollGuru in a subsequent step. Nothing is sent here.
        metadata['gps_csv'] = point_csv(trip['points'])
        trips.append(metadata)
    skipped = [{k: v for k, v in trip.items() if k != 'points'}
               for trip in result['skipped']]
    output = {
        'vehicle_id': vehicle_id,
        'vehicle_class': result['class'],
        'tollguru_type': result['tollguru_type'],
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
        'manifest': {key: result[key] for key in (
            'merged_boundaries', 'recovered_fragments', 'unpriceable_fragments',
            'bridge_calls', 'boundary_decisions',
        )},
    }
    print(json.dumps(output, separators=(',', ':'), default=str))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'trip_bridge failed: {exc}', file=sys.stderr)
        sys.exit(1)
