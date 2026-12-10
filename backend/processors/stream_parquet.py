"""Stream Parquet as JSON Lines to stdout. Never print logs to stdout."""
import json
import sys
from datetime import datetime, timezone
import pyarrow.parquet as pq


def as_utc(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    if isinstance(value, str):
        text = value.replace('Z', '+00:00')
        value = datetime.fromisoformat(text)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    raise ValueError('Unsupported timestamp type')


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit('Usage: stream_parquet.py <file.parquet> [vehicle_id]')
    path = sys.argv[1]
    filter_id = sys.argv[2] if len(sys.argv) == 3 else None
    source = pq.ParquetFile(path)
    required = ['vehicle_id', 'timestamp', 'latitude', 'longitude']
    missing = [c for c in required if c not in source.schema_arrow.names]
    if missing:
        raise SystemExit(f'Missing Parquet columns: {missing}')
    invalid = 0
    for record_batch in source.iter_batches(batch_size=5000, columns=required):
        values = record_batch.to_pydict()
        for vehicle, stamp, lat, lon in zip(*(values[c] for c in required)):
            if filter_id is not None and str(vehicle) != filter_id:
                continue
            try:
                record = {'vehicle_id': str(vehicle).strip(), 'timestamp': as_utc(stamp),
                          'latitude': float(lat), 'longitude': float(lon)}
                if not record['vehicle_id']:
                    invalid += 1
                    continue
                print(json.dumps(record, allow_nan=False), flush=False)
            except (TypeError, ValueError, OverflowError):
                invalid += 1
    print(f'Skipped {invalid} malformed GPS records', file=sys.stderr)


if __name__ == '__main__':
    main()
