'use client';

import { useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { refreshAllData, useVehicleConfig } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { formatDateTime, formatInteger } from '@/lib/format';
import { backendOperations, type DetectionOptions } from '@/services/http-api';

type Operation = 'detect' | 'calculate' | 'legacy';
const labels = { detect: 'Detect trips', calculate: 'Calculate trip tolls', legacy: 'Run legacy calculation' };

function parseIntervals(text: string): NonNullable<DetectionOptions['protected_intervals']> | undefined {
  if (!text.trim()) return undefined;
  const intervals: unknown = JSON.parse(text);
  const valid = Array.isArray(intervals) && intervals.every((value) => value &&
    typeof value.vehicle_id === 'string' && typeof value.start === 'string' && typeof value.end === 'string' &&
    Date.parse(value.start) < Date.parse(value.end));
  if (!valid) throw new Error('Enter an array of intervals with vehicle_id, start, and end timestamps in order.');
  return intervals;
}

export function LiveProcessingPipeline() {
  const status = useSWR(['processing-status'], backendOperations.getProcessingStatus, { refreshInterval: 15000 });
  const vehicles = useVehicleConfig();
  const [operation, setOperation] = useState<Operation>('detect');
  const [running, setRunning] = useState(false);
  const [selection, setSelection] = useState<string[]>([]);
  const [result, setResult] = useState<{ title: string; rows: Array<{ key: string; label: string; status: string; details: string }> } | null>(null);

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const date = String(form.get('processing-date') ?? '') || undefined;
    const value = String(form.get('processing-limit') ?? '');
    const useAll = form.get('processing-all') === 'on' && operation !== 'detect';
    const ids = useAll ? 'all' : selection.join(',');
    if (!ids || (!useAll && selection.length > 50)) {
      toast.error('Select between 1 and 50 vehicles.');
      return;
    }

    setRunning(true);
    setResult(null);
    try {
      if (operation === 'detect') {
        const data = await backendOperations.detectTrips({
          vehicles: ids, date, min_trip_km: value ? Number(value) : undefined,
          protected_intervals: parseIntervals(String(form.get('processing-intervals') ?? '')),
        });
        setResult({
          title: `${data.total_trips_detected} trips detected · ${data.total_trips_saved} saved`,
          rows: data.vehicles.map((row) => ({
            key: row.vehicle_id, label: row.vehicle_id, status: row.status,
            details: row.details ?? `${row.trips_detected} detected, ${row.trips_saved} saved`,
          })),
        });
      } else {
        const calculate = operation === 'legacy' ? backendOperations.calculateLegacy : backendOperations.calculateTolls;
        const data = await calculate({ vehicles: ids, date, max_calls: value ? Number(value) : undefined });
        setResult({
          title: `${data.api_calls} provider calls · ${data.results.length} results`,
          rows: data.results.map((row, index) => ({
            key: String(index), label: row.trip_id ?? [row.vehicle_id, row.date].filter(Boolean).join(' '),
            status: row.status,
            details: row.error ? `${row.error.code}: ${row.error.message}` :
              [row.details, row.cached && 'Cached', row.toll_count != null && `${row.toll_count} tolls`].filter(Boolean).join(' · '),
          })),
        });
      }
    } catch (error) {
      toast.error(getErrorMessage(error, 'Processing failed.'));
    } finally {
      setRunning(false);
      void refreshAllData();
    }
  }

  return (
    <SectionCard title="Processing pipeline" description="Detect trips from imported GPS points, then calculate tolls for the saved trips.">
      <div className="space-y-6">
        <DataState data={status.data} error={status.error} onRetry={() => void status.mutate()} rows={2} loadingLabel="Loading processing status">
          {(value) => (
            <div className="space-y-2">
              <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                {([
                  ['Vehicles processed', value.vehicles_processed], ['Trips detected', value.trips_detected],
                  ['Completed', value.completed_trips], ['Pending', value.pending_trips], ['Failed', value.failed_trips],
                ] as const).map(([label, count]) => (
                  <div key={label}><dt className="text-sm text-muted-foreground">{label}</dt><dd className="font-medium">{formatInteger(count)}</dd></div>
                ))}
              </dl>
              <p className="text-sm text-muted-foreground">Last saved change {formatDateTime(value.last_processed_at)}</p>
            </div>
          )}
        </DataState>

        <form onSubmit={(event) => void run(event)} className="space-y-4">
          <fieldset disabled={running} className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="processing-operation">Operation</Label>
              <select id="processing-operation" className={SELECT_CLASS} value={operation} onChange={(event) => {
                setOperation(event.target.value as Operation);
                setResult(null);
              }}>
                {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </div>
            <div className="space-y-2">
              <Label htmlFor="processing-date">UTC date (optional)</Label>
              <Input id="processing-date" name="processing-date" type="date" />
            </div>
            <div className="space-y-2">
              <Label htmlFor="processing-vehicles">Vehicles</Label>
              <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} rows={2} loadingLabel="Loading vehicles">
                {(rows) => (
                  <select id="processing-vehicles" className={`${SELECT_CLASS} h-auto w-full`} size={5} multiple value={selection}
                    onChange={(event) => setSelection(Array.from(event.target.selectedOptions, (item) => item.value))}>
                    {rows.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
                  </select>
                )}
              </DataState>
              <p className="text-sm text-muted-foreground">{selection.length} selected. Hold Ctrl or Command to select multiple.</p>
              {operation !== 'detect' && (
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="processing-all" /> All vehicles</label>
              )}
            </div>
            <div key={operation} className="space-y-2">
              <Label htmlFor="processing-limit">{operation === 'detect' ? 'Minimum distance (km)' : 'Maximum provider calls'}</Label>
              <Input id="processing-limit" name="processing-limit" type="number"
                min={operation === 'detect' ? 0 : 1} max={operation === 'calculate' ? 100 : 1000}
                step={operation === 'detect' ? 'any' : 1} placeholder={operation === 'calculate' ? '10' : '1'} />
              {operation !== 'detect' && <p className="text-sm text-muted-foreground">Uncached calculations can use your TollGuru quota.</p>}
            </div>
            {operation === 'detect' && (
              <details className="space-y-2 md:col-span-2">
                <summary className="cursor-pointer text-sm">Protected ticket intervals (optional)</summary>
                <Label htmlFor="processing-intervals">Intervals as JSON</Label>
                <Textarea id="processing-intervals" name="processing-intervals" placeholder='[{"vehicle_id":"unit-id","start":"2026-12-02T10:00:00Z","end":"2026-12-02T11:00:00Z"}]' />
              </details>
            )}
          </fieldset>
          <Button type="submit" disabled={running}>{running ? 'Running…' : labels[operation]}</Button>
        </form>

        {result && (
          <div aria-live="polite" className="space-y-2 border-t pt-4">
            <p className="font-medium">{result.title}</p>
            <ul className="max-h-80 divide-y overflow-y-auto">
              {result.rows.map((row) => (
                <li key={row.key} className="flex flex-wrap items-center gap-2 py-2 text-sm">
                  <span className="break-all font-medium">{row.label}</span>
                  <StatusBadge tone={row.status === 'completed' || row.status === 'cached' ? 'mint' : row.status === 'failed' || row.status === 'error' ? 'pink' : 'yellow'}>
                    {row.status.replaceAll('_', ' ')}
                  </StatusBadge>
                  {row.details && <span className="text-muted-foreground">{row.details}</span>}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </SectionCard>
  );
}
