#!/usr/bin/env python3
"""Day 3 comparison worker. Reads one JSON document on stdin, emits one JSON document.

Rust handles MongoDB. The worker calls TollGuru and writes local CSV/Markdown reports.
No secret values are written to output. Stdout is reserved for JSON.
"""
import csv
from collections import Counter
import hashlib
import io
import json
import math
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from trip_engine import Point, clean_points, split_vehicle, point_csv, utc, iso, km, vehicle_class
from trip_bridge import tollguru_vehicle_type


class InsufficientGps(ValueError):
    pass


def get_field(d, *keys):
    if not isinstance(d, dict):
        return None
    for key in keys:
        if key in d and d[key] is not None:
            return d[key]
    return None


def chunks_30m(points):
    """Fixed 30-minute UTC clock windows (not rolling 30 mins)."""
    bins = {}
    for p in points:
        ts = p.timestamp
        start = ts.replace(minute=30 * (ts.minute // 30), second=0, microsecond=0)
        bins.setdefault(start, []).append(p)
    return [bins[k] for k in sorted(bins)]


def ticket_info(toll):
    """Ticket evidence only: do not interpret a barrier as a ticket toll."""
    typ = str(get_field(toll, 'type', 'tollType', 'collectionType') or '').lower()
    if 'ticket' not in typ and 'closed' not in typ:
        return None
    entry = get_field(toll, 'entryTime', 'entry_time', 'entryTimestamp')
    exit_ = get_field(toll, 'exitTime', 'exit_time', 'exitTimestamp')
    # Some APIs nest entry and exit; do not assume a single 'arrival' is both.
    e = get_field(toll, 'entry', 'start')
    x = get_field(toll, 'exit', 'end')
    if isinstance(e, dict):
        entry = entry or get_field(e, 'timestamp_formatted', 'timestamp', 'time', 'arrivalTime') or get_field(e.get('arrival'), 'time')
    if isinstance(x, dict):
        exit_ = exit_ or get_field(x, 'timestamp_formatted', 'timestamp', 'time', 'arrivalTime') or get_field(x.get('arrival'), 'time')
    return {'road': get_field(toll, 'road', 'name', 'id') or get_field(x, 'road') or get_field(e, 'road'),
            'entry': entry, 'exit': exit_}


def ticket_intervals(full_day_response):
    """Only verified entry/exit pairs can protect a split boundary."""
    protected, unresolved = [], []
    for toll in get_field(get_field(full_day_response, 'route') or {}, 'tolls') or []:
        info = ticket_info(toll)
        if not info:
            continue
        try:
            if info['entry'] and info['exit']:
                a, b = utc(info['entry']), utc(info['exit'])
                if a <= b:
                    protected.append((a, b, info['road']))
                else:
                    unresolved.append(info)
            else:
                unresolved.append(info)
        except (TypeError, ValueError):
            unresolved.append(info)
    return protected, unresolved


def response_metrics(body):
    route = get_field(body, 'route') or {}
    tolls = get_field(route, 'tolls')
    if tolls is None and route.get('hasTolls') is False:
        tolls = []
    if not isinstance(tolls, list) or (route.get('hasTolls') is True and not tolls) or (route.get('hasTolls') is False and tolls):
        raise ValueError('TollGuru returned an invalid or missing toll list')
    costs = get_field(route, 'costs') or {}
    # Prefer the tag price; do not confuse fuel with tolls.
    # Null is unknown, and is not necessarily zero.
    amount = get_field(costs, 'tag')
    if amount is None:
        amount = get_field(costs, 'minimumTollCost')
    if amount is None and not tolls:
        amount = 0.0
    try:
        amount = float(amount) if amount is not None else None
    except (TypeError, ValueError):
        amount = None
    if amount is not None and (not math.isfinite(amount) or amount < 0):
        amount = None
    return {
        'toll_count': len(tolls), 'toll_cost': amount,
        'currency': get_field(get_field(body, 'summary') or {}, 'currency'),
        'tolls': [{
            'id': get_field(t, 'id'), 'road': get_field(t, 'road'),
            'name': get_field(t, 'name'), 'type': get_field(t, 'type'),
            'tag_cost': get_field(t, 'tagCost'),
            'arrival': get_field(get_field(t, 'arrival') or {}, 'time'),
        } for t in tolls],
        'ticket_toll_count': sum(ticket_info(t) is not None for t in tolls),
    }


def call_tollguru(csv_body, tollguru_type, label, api_url, api_key, call_state, sender=None):
    """Retry transient failures, but never turn a failed route into a zero-toll result."""
    if sender is not None:
        call_state['calls'] += 1
        return sender(csv_body, tollguru_type, label)

    query = urlencode({
        'mapProvider': 'osrm',
        'vehicle': json.dumps({'type': tollguru_type}, separators=(',', ':')),
        'vehicleName': label,
        'isAsync': 'false',
    })
    sep = '&' if '?' in api_url else '?'
    url = api_url + sep + query

    request = Request(
        url,
        data=csv_body.encode('utf-8'),
        method='POST',
        headers={'Content-Type': 'text/csv', 'x-api-key': api_key},
    )
    max_attempts = max(1, min(int(os.getenv('DAY3_RETRY_ATTEMPTS', '2')), 3))
    for attempt in range(max_attempts):
        if call_state['calls'] >= call_state['max_calls']:
            raise RuntimeError('TollGuru call budget exhausted')
        call_state['calls'] += 1
        try:
            with urlopen(request, timeout=65) as resp:
                body = resp.read(12_000_000).decode('utf-8')
                data = json.loads(body)
                if not isinstance(data, dict) or str(data.get('status', '')).lower() not in ('ok', ''):
                    raise ValueError('TollGuru returned an unsuccessful result')
                if 'route' not in data:
                    raise ValueError('API response missing route')
                return data
        except HTTPError as exc:
            message = exc.read(450).decode('utf-8', 'replace').replace(api_key, '[redacted]')
            # 500 from map matching may be input-dependent. One retry is useful
            # to rule out a transient backend outage; repetition cannot repair
            # an invalid trace.
            retryable = exc.code in (429, 500, 502, 503, 504)
            if not retryable or attempt + 1 >= max_attempts or call_state['calls'] >= call_state['max_calls']:
                if exc.code == 429:
                    call_state['rate_limited'] = True
                raise RuntimeError(f'HTTP {exc.code}: {message}') from exc
            delay = min(8.0, 2.0 ** attempt)
            retry_after = exc.headers.get('Retry-After')
            if retry_after and retry_after.isdigit():
                delay = max(delay, float(retry_after))
                if delay > 30:
                    call_state['rate_limited'] = True
                    raise RuntimeError('HTTP 429: Retry-After exceeds the synchronous retry window') from exc
            time.sleep(delay)
        except (URLError, TimeoutError) as exc:
            if attempt + 1 >= max_attempts:
                raise RuntimeError('TollGuru network request did not complete') from exc
            time.sleep(min(8.0, 2.0 ** attempt))


def gps_segment_diagnostics(points):
    """Local diagnostics; never changes the GPS points sent to TollGuru."""
    if len(points) < 2:
        return {'gps_points': len(points)}
    gaps_over_5m = 0
    max_gap_sec = 0.0
    same_coordinate_pairs = 0
    nonpositive_time_steps = 0
    max_observed_kmh = 0.0
    jumps_over_160kmh = 0
    for prev, current in zip(points, points[1:]):
        seconds = (current.timestamp - prev.timestamp).total_seconds()
        if seconds <= 0:
            nonpositive_time_steps += 1
            continue
        max_gap_sec = max(max_gap_sec, seconds)
        if seconds > 300:
            gaps_over_5m += 1
        distance = km(prev, current)
        if distance < 0.005:
            same_coordinate_pairs += 1
        speed = distance / (seconds / 3600)
        max_observed_kmh = max(max_observed_kmh, speed)
        if speed > 160:
            jumps_over_160kmh += 1
    return {
        'gps_points': len(points),
        'gaps_over_5min': gaps_over_5m,
        'max_gap_seconds': round(max_gap_sec, 1),
        'near_stationary_pairs_under_5m': same_coordinate_pairs,
        'nonpositive_timestamp_steps': nonpositive_time_steps,
        'max_observed_speed_kmh': round(max_observed_kmh, 1),
        'speed_jumps_over_160kmh': jumps_over_160kmh,
    }



def write_failed_segment(points, vehicle, date, mode, segment_number):
    """Write the exact failing CSV for debugging, when explicitly enabled."""
    dest = os.getenv('DAY3_DEBUG_SEGMENTS_DIR', '').strip()
    if not dest:
        return None
    directory = Path(dest)
    directory.mkdir(parents=True, exist_ok=True)
    # vehicle IDs may be external input: avoid path traversal via sanitization.
    safe_vehicle = ''.join(c if c.isalnum() or c in '-_' else '_' for c in vehicle)[:80]
    safe_mode = ''.join(c if c.isalnum() or c in '-_' else '_' for c in mode)[:40]
    target = directory / f'{safe_vehicle}_{date}_{safe_mode}_{segment_number}.csv'
    target.write_text(point_csv(points), encoding='utf-8')
    return str(target)

def unique_label(vehicle, date, mode, n):
    return f'{vehicle}_{date}_{mode}_{n}'


def run_segments(groups, vehicle, date, mode, vehicle_type, api_url, api_key, call_state, sender=None):
    rows = []
    for i, points in enumerate(groups, start=1):
        if len(points) < 2:
            rows.append({'segment': i, 'status': 'insufficient_points', 'points': len(points),
                         'start': iso(points[0].timestamp), 'end': iso(points[-1].timestamp),
                         'toll_count': None, 'toll_cost': None})
            continue
        if call_state['calls'] >= call_state['max_calls'] or call_state.get('rate_limited'):
            rows.append({'segment': i, 'status': 'not_called_rate_limit' if call_state.get('rate_limited') else 'not_called_budget',
                         'points': len(points),
                         'start': iso(points[0].timestamp), 'end': iso(points[-1].timestamp),
                         'toll_count': None, 'toll_cost': None})
            continue
        try:
            body = call_tollguru(point_csv(points), vehicle_type,
                                 unique_label(vehicle, date, mode, i), api_url, api_key, call_state, sender)
            metric = response_metrics(body)
            rows.append({'segment': i, 'status': 'ok', 'points': len(points),
                         'start': iso(points[0].timestamp), 'end': iso(points[-1].timestamp),
                         **metric, '_api': body})
        except Exception as exc:
            rows.append({'segment': i, 'status': 'error', 'points': len(points),
                         'start': iso(points[0].timestamp), 'end': iso(points[-1].timestamp),
                         'error': str(exc)[:500], 'gps_diagnostics': gps_segment_diagnostics(points),
                         'debug_csv': write_failed_segment(points, vehicle, date, mode, i),
                         'toll_count': None, 'toll_cost': None})
    return rows


def summarize(rows):
    complete = bool(rows) and all(r['status'] == 'ok' for r in rows)
    toll_counts = [r['toll_count'] for r in rows if r['status'] == 'ok']
    amounts = [r['toll_cost'] for r in rows if r['status'] == 'ok']
    currencies = {r['currency'] for r in rows if r.get('currency')}
    errors = [{'segment': r['segment'], 'error': r.get('error', r['status'])}
              for r in rows if r['status'] != 'ok']
    errors.extend({'segment': r['segment'], 'error': 'Toll cost is unavailable'}
                  for r in rows if r['status'] == 'ok' and r['toll_cost'] is None)
    if len(currencies) > 1:
        errors.append({'segment': None, 'error': 'Strategy returned multiple currencies'})
    complete = complete and not errors
    success = sum(r['status'] == 'ok' and r['toll_cost'] is not None for r in rows)
    return {'status': 'complete' if complete else 'incomplete',
            'segments': len(rows), 'successes': success, 'successful_segments': success,
            'failed_segments': len(rows) - success, 'errors': errors,
            'toll_count': sum(toll_counts) if complete else None,
            'toll_cost': round(sum(amounts), 2) if complete and all(v is not None for v in amounts) else None,
            'currency': next(iter(currencies)) if len(currencies) == 1 else None}


def affected_boundaries(groups, protected):
    result = []
    for idx in range(len(groups) - 1):
        a, b = groups[idx][-1].timestamp, groups[idx + 1][0].timestamp
        for start, end, road in protected:
            if start <= b and end >= a and start < b and end > a:
                result.append({'index': idx, 'road': road, 'boundary': iso(b)})
                break
    return result


def merge_protected(groups, protected):
    """Join adjacent segments if verified ticket interval crosses a boundary.

    Can merge multiple consecutive boundaries; repeated entries on same road are
    kept as separate intervals rather than collapsed by road name.
    """
    if not groups:
        return []
    merged = [list(groups[0])]
    for nxt in groups[1:]:
        prev = merged[-1]
        a, b = prev[-1].timestamp, nxt[0].timestamp
        crosses = any(start < b and end > a for start, end, _ in protected)
        if crosses:
            prev.extend(nxt)
        else:
            merged.append(list(nxt))
    return merged


def compare(reference, other):
    if reference['status'] != 'complete' or other['status'] != 'complete':
        return {'status': 'incomplete', 'reason': 'At least one segment failed or price was unknown'}
    if reference['currency'] != other['currency']:
        return {'status': 'incomplete', 'reason': 'Strategy currencies differ',
                'toll_count_difference': other['toll_count'] - reference['toll_count'], 'toll_cost_difference': None}
    return {'status': 'compared',
            'toll_count_difference': other['toll_count'] - reference['toll_count'],
            'toll_cost_difference': round(other['toll_cost'] - reference['toll_cost'], 2)}


def toll_event_differences(reference_rows, candidate_rows):
    """Show which returned toll events differ, without claiming IDs prove truth."""
    def tally(rows):
        counter = Counter()
        labels = {}
        for row in rows:
            if row.get('status') != 'ok':
                continue
            for toll in row.get('tolls', []):
                key = (str(toll.get('id')), str(toll.get('road')), str(toll.get('name')))
                counter[key] += 1
                labels[key] = {'id': toll.get('id'), 'road': toll.get('road'), 'name': toll.get('name')}
        return counter, labels
    a, labels_a = tally(reference_rows)
    b, labels_b = tally(candidate_rows)
    missing = []
    extra = []
    for key, count in (a - b).items():
        missing.append({**labels_a[key], 'count_difference': count})
    for key, count in (b - a).items():
        extra.append({**labels_b[key], 'count_difference': count})
    return {'missing_or_fewer_than_whole_day': missing,
            'extra_or_more_than_whole_day': extra}


def analyze(payload, sender=None):
    vehicle = str(payload['vehicle_id'])
    config = payload['vehicle_config']
    raw = payload['points']
    if len(raw) < 2:
        raise InsufficientGps('Vehicle has fewer than 2 GPS points')
    clean, quality = clean_points(raw, vehicle)
    if len(clean) < 2:
        raise InsufficientGps('Fewer than 2 usable points after cleaning')
    date = clean[0].timestamp.strftime('%Y-%m-%d')
    vclass, (_, _, _, _, default_type) = vehicle_class(config)
    tollguru_type = tollguru_vehicle_type(config, default_type)
    api_url = os.getenv('TOLLGURU_API_URL')
    api_key = os.getenv('TOLLGURU_API_KEY', '')
    if not api_key and sender is None:
        raise ValueError('TOLLGURU_API_KEY not configured')
    if not api_url and sender is None:
        raise ValueError('TOLLGURU_API_URL not configured')
    calls = {'calls': 0, 'max_calls': int(os.getenv('DAY3_MAX_CALLS', '80'))}

    # Whole-day reference, used only as comparison; not proof of actual tolls.
    full = run_segments([clean], vehicle, date, 'whole_day', tollguru_type, api_url, api_key, calls, sender)
    raw_full = full[0].get('_api') if full and full[0]['status'] == 'ok' else None
    protected, unresolved = ticket_intervals(raw_full) if raw_full else ([], [])

    day2 = split_vehicle(clean, vehicle, config, [], min_trip_km=1.0)
    day2_groups = [t['points'] for t in day2['trips']]
    stored = payload.get('stored_trips', [])
    if stored:
        day2_groups = [
            [Point(vehicle, float(row['latitude']), float(row['longitude']), utc(row['timestamp']))
             for row in csv.DictReader(io.StringIO(trip['gps_csv']))]
            for trip in stored
        ]
    d2 = run_segments(day2_groups, vehicle, date, 'day2', tollguru_type, api_url, api_key, calls, sender)
    half_hour_groups = chunks_30m(clean)
    short = run_segments(half_hour_groups, vehicle, date, '30min', tollguru_type, api_url, api_key, calls, sender)

    # A ticket road cannot be split at a verified entry-to-exit interval.
    # Where the response lacks those times we report uncertainty rather than
    # inventing a merge or claiming exact protection.
    ticket_repaired = {}
    affected = affected_boundaries(day2_groups, protected)
    for mode, groups in [('day2', day2_groups), ('thirty_min', half_hour_groups)]:
        affected_here = affected_boundaries(groups, protected)
        if affected_here:
            repaired_groups = merge_protected(groups, protected)
            repaired_rows = run_segments(repaired_groups, vehicle, date, 'ticket_repaired_' + mode,
                                          tollguru_type, api_url, api_key, calls, sender)
            ticket_repaired[mode] = {
                'boundaries': affected_here,
                'summary': summarize(repaired_rows), 'segments': scrub(repaired_rows),
                'comparison_to_whole_day': compare(summarize(full), summarize(repaired_rows))
            }

    summaries = {'whole_day': summarize(full), 'day2': summarize(d2), 'thirty_min': summarize(short)}
    reasons = []
    for name, rows in [('day2', d2), ('thirty_min', short)]:
        comp = compare(summaries['whole_day'], summaries[name])
        if comp['status'] == 'compared' and (comp['toll_count_difference'] or comp['toll_cost_difference']):
            reasons.append(f'{name} differs from whole-day; segmentation, map-matching, or ticket-road continuity may explain this. Review toll IDs and road names.')
    if unresolved:
        reasons.append('Ticket tolls detected without reliable entry+exit timestamps; automatic toll-safe split cannot be guaranteed.')
    if any(len(x) < 2 for x in half_hour_groups):
        reasons.append('Some 30-minute windows have only one point; they cannot be routed and the comparison is incomplete.')
    if day2['skipped']:
        reasons.append(f"Day 2 excluded {len(day2['skipped'])} small or stationary segments.")
    if not raw_full:
        reasons.append('Whole-day TollGuru request failed, so reference totals are unavailable.')
    if any(row.get('status') == 'error' for row in d2):
        reasons.append('Day 2 segments failed map matching. Check gps_diagnostics for gaps and jumps. '
                       'Do not substitute 30-minute totals as the Day 2 result; they are a different strategy. '
                       'Investigate the offending raw GPS segment or ask the TollGuru team to inspect it.')
    output = {
        'vehicle_id': vehicle, 'date': date, 'vehicle_class': vclass, 'tollguru_type': tollguru_type,
        'gps_points_raw': len(raw), 'gps_points_clean': len(clean), 'quality': quality,
        'day2_threshold_minutes': day2['threshold_minutes'],
        'detected_trips': len(day2_groups),
        'day2_source': 'stored_trips' if stored else 'trip_engine',
        'api_calls': calls['calls'], 'api_max_calls': calls['max_calls'],
        'modes': {
            'whole_day': {'summary': summaries['whole_day'], 'segments': scrub(full)},
            'day2': {'summary': summaries['day2'], 'segments': scrub(d2)},
            'thirty_min': {'summary': summaries['thirty_min'], 'segments': scrub(short)},
        },
        'comparison': {
            'day2_vs_whole': {**compare(summaries['whole_day'], summaries['day2']),
                              **toll_event_differences(full, d2)},
            'thirty_min_vs_whole': {**compare(summaries['whole_day'], summaries['thirty_min']),
                                   **toll_event_differences(full, short)}
        },
        'ticket_evidence': {
            'verified_intervals': [{'entry': iso(a), 'exit': iso(b), 'road': road} for a,b,road in protected],
            'unresolved_ticket_tolls': unresolved,
            'boundaries_crossed': affected,
            'ticket_repaired': ticket_repaired,
        },
        'reasons': reasons,
        'dashboard_comparison': {'status': 'not_available', 'reason': 'Supply a verified TollTally baseline separately'},
        'disclaimer': 'Whole-day TollGuru results are a comparison baseline, not verified ground truth. Automatic ticket protection only uses explicit entry/exit evidence.'
    }
    if payload.get('dashboard_reference'):
        ref = payload['dashboard_reference']
        output['dashboard_comparison'] = compare_dashboard(summaries, ref)
    return output


def scrub(rows):
    return [{k:v for k,v in row.items() if k != '_api'} for row in rows]


def compare_dashboard(summaries, ref):
    try:
        count = int(ref['toll_count'])
        cost = float(ref['total_cost'])
    except (ValueError, KeyError, TypeError):
        return {'status':'invalid_reference'}
    result = {'status':'compared', 'dashboard_toll_count':count, 'dashboard_total_cost':cost,
              'dashboard_currency':ref.get('currency'), 'by_mode':{}}
    for name, summ in summaries.items():
        if summ['status'] != 'complete':
            result['by_mode'][name] = {'status':'incomplete'}
        else:
            result['by_mode'][name] = {'toll_count_difference':summ['toll_count']-count,
                                      'toll_cost_difference':round(summ['toll_cost']-cost,2)}
    return result


def append_reports(result, output_dir):
    """Append/update vehicle-day summary; maintain docs/accuracy.md without inventing values."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    summary_file = directory / 'day3_summary.csv'
    columns = ['vehicle_id','date','mode','status','segments','toll_count','toll_cost','currency','api_calls']
    old = []
    if summary_file.exists():
        with summary_file.open(newline='', encoding='utf-8') as f:
            old = list(csv.DictReader(f))
    old = [r for r in old if not (r.get('vehicle_id') == result['vehicle_id'] and r.get('date') == result['date'])]
    for mode, entry in result['modes'].items():
        s = entry['summary']
        old.append({'vehicle_id':result['vehicle_id'], 'date':result['date'], 'mode':mode,
                    'status':s['status'], 'segments':s['segments'], 'toll_count':s['toll_count'],
                    'toll_cost':s['toll_cost'], 'currency':s['currency'], 'api_calls': result['api_calls']})
    with summary_file.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(old)
    # Keep one dated analysis per vehicle; a separate compiled accuracy.md can be
    # assembled after 5 vehicle-days with dashboard baselines.
    notes = directory / 'day3_accuracy.md'
    title = '# TollTally Day 3 — Accuracy Checks\n\n'
    if not notes.exists():
        notes.write_text(title + 'Whole-day TollGuru is a diagnostic baseline, not ground truth. Dashboard baselines need verification.\n\n', encoding='utf-8')
    note_key = f"## {result['vehicle_id']} — {result['date']}"
    with notes.open('a', encoding='utf-8') as f:
        f.write(f'\n{note_key}\n\n')
        f.write('| Strategy | Status | Segments | Toll count | Toll cost |\n|---|---|---:|---:|---:|\n')
        for mode, item in result['modes'].items():
            s = item['summary']
            f.write(f"| {mode} | {s['status']} | {s['segments']} | {s['toll_count']} | {s['toll_cost']} |\n")
        f.write(f"\nDashboard comparison: {result['dashboard_comparison']['status']}.\n\n")
        for reason in result['reasons']:
            f.write(f'- {reason}\n')
    return str(summary_file), str(notes)


def main():
    payload = json.load(sys.stdin)
    result = analyze(payload)
    # Analysis persists to MongoDB in Rust; local files are for submission.
    directory = os.getenv('DAY3_RESULTS_DIR')
    if directory:
        csv_path, accuracy_path = append_reports(result, directory)
        result['output_files'] = {'day3_summary_csv': csv_path, 'accuracy_md': accuracy_path}
    print(json.dumps(result, separators=(',', ':'), default=str))


if __name__ == '__main__':
    try:
        main()
    except InsufficientGps as exc:
        print(f'Day 3 failed: {exc}', file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f'Day 3 failed: {exc}', file=sys.stderr)
        sys.exit(1)
