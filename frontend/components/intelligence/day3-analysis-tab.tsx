'use client';

import { useState, type FormEvent } from 'react';
import { DataState } from '@/components/shared/data-state';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useVehicleConfig } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { formatCurrency, formatInteger } from '@/lib/format';
import { backendOperations, type Day3Analysis } from '@/services/http-api';

const strategies = [
  ['whole_day', 'Whole day'],
  ['day2', 'Detected trips'],
  ['thirty_min', '30-minute segments'],
] as const;
const comparisons = [
  ['day2_minus_whole_day', 'Detected trips minus whole day'],
  ['thirty_min_minus_whole_day', '30-minute segments minus whole day'],
] as const;

export function Day3AnalysisTab() {
  const vehicles = useVehicleConfig();
  const [result, setResult] = useState<Day3Analysis | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');

  async function analyze(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const vehicle = String(values.get('analysis-vehicle') ?? '');
    if (!vehicle) return;
    setRunning(true);
    setError('');
    setResult(null);
    try {
      setResult(await backendOperations.analyze(
        vehicle, String(values.get('analysis-date') ?? '') || undefined, values.get('analysis-retry') === 'on',
      ));
    } catch (failure) {
      setError(getErrorMessage(failure, 'Analysis failed.'));
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="space-y-6">
      <SectionCard title="Route strategy analysis" description="Compare TollGuru results for one vehicle and UTC day. Leave the date blank to use the latest day with enough GPS points.">
        <form onSubmit={(event) => void analyze(event)} className="space-y-4">
          <fieldset disabled={running} className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="analysis-vehicle">Vehicle</Label>
              <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} rows={1} loadingLabel="Loading vehicles">
                {(rows) => (
                  <select required name="analysis-vehicle" id="analysis-vehicle" className={`${SELECT_CLASS} w-full`} defaultValue="">
                    <option value="" disabled>Select a vehicle</option>
                    {rows.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
                  </select>
                )}
              </DataState>
            </div>
            <div className="space-y-2">
              <Label htmlFor="analysis-date">UTC date</Label>
              <Input id="analysis-date" name="analysis-date" type="date" />
            </div>
            <label className="flex items-center gap-2 text-sm sm:col-span-2">
              <input type="checkbox" name="analysis-retry" /> Recalculate instead of reusing saved analysis
            </label>
          </fieldset>
          <p className="text-sm text-muted-foreground">Uncached analysis can use your TollGuru quota.</p>
          <Button type="submit" disabled={running || !vehicles.data?.length}>{running ? 'Analyzing…' : 'Analyze routes'}</Button>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        </form>
      </SectionCard>

      {result && (
        <SectionCard title={`Results for ${result.date}`} description={`${result.vehicle_id} · ${result.detected_trips} detected trips · ${result.cached ? 'Saved analysis' : `${result.api_calls} provider calls`}`}>
          <div className="space-y-4" aria-live="polite">
            <div className="grid gap-4 lg:grid-cols-3">
              {strategies.map(([key, label]) => {
                const { summary, segments } = result.modes[key];
                return (
                  <div key={key} className="space-y-2 rounded-lg border p-4 text-sm">
                    <h3 className="font-medium">{label}</h3>
                    <StatusBadge tone={summary.status === 'complete' ? 'mint' : 'yellow'}>{summary.status}</StatusBadge>
                    <p>{summary.successful_segments} of {summary.segments} segments completed</p>
                    <p>{formatInteger(summary.toll_count)} crossings · {formatCurrency(summary.toll_cost, summary.currency)}</p>
                    {summary.errors?.map((item, index) => <p key={index} className="text-destructive">Segment {item.segment}: {item.error}</p>)}
                    {!!segments.length && <Details title="Segment results" data={segments} />}
                  </div>
                );
              })}
            </div>
            <dl className="space-y-2 text-sm">
              {comparisons.map(([key, label]) => {
                const delta = result.daily_comparison[key];
                return <div key={key}><dt className="font-medium">{label}</dt><dd>{delta.status === 'compared' ?
                  `${formatInteger(delta.toll_count_difference)} crossings · ${formatCurrency(delta.toll_cost_difference, result.modes.whole_day.summary.currency)}` :
                  'Comparison unavailable'}</dd></div>;
              })}
              <div><dt className="font-medium">Detection source</dt><dd>{result.day2_source.replaceAll('_', ' ')}</dd></div>
            </dl>
            {result.reasons?.map((reason) => <p className="text-sm text-muted-foreground" key={reason}>{reason}</p>)}
            {result.disclaimer && <p className="text-sm text-muted-foreground">{result.disclaimer}</p>}
            <Details title="GPS quality" data={result.quality} />
            <Details title="Ticket evidence" data={result.ticket_evidence} />
            <Details title="Comparison diagnostics" data={result.comparison} />
            <Details title="Baseline comparison" data={result.dashboard_comparison} />
          </div>
        </SectionCard>
      )}
    </div>
  );
}

function Details({ title, data }: { title: string; data: unknown }) {
  if (data == null) return null;
  return (
    <details className="text-sm">
      <summary className="cursor-pointer font-medium">{title}</summary>
      <pre className="mt-2 max-h-80 overflow-auto rounded-md bg-muted p-3 text-xs">{JSON.stringify(data, null, 2)}</pre>
    </details>
  );
}
