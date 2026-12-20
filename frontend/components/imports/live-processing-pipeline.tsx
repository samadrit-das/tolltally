"use client";

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { LoaderCircle } from 'lucide-react';
import { toast } from 'sonner';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { refreshAllData, useVehicleConfig } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { formatInteger } from '@/lib/format';
import { backendOperations, type ActiveImport, type DetectionResult, type TollJob } from '@/services/http-api';
import { TripProgress } from './trip-progress';

const active = (job: TollJob) => job.status === 'queued' || job.status === 'running';
const labels: Record<TollJob['status'], string> = {
  queued: 'Queued',
  running: 'Running',
  completed: 'Completed',
  completed_with_errors: 'Completed with errors',
  failed: 'Failed',
};

async function download(id: string) {
  try {
    downloadBlob(await backendOperations.downloadTollJob(id), 'toll-processing-result.csv');
  } catch (error) {
    toast.error(getErrorMessage(error, 'Could not download the toll report.'));
  }
}

export function LiveProcessingPipeline({ activeImport }: { activeImport: ActiveImport | null }) {
  const jobs = useSWR('toll-jobs', backendOperations.getTollJobs, {
    errorRetryCount: 3,
  });
  const { mutate: updateJobs } = jobs;
  const vehicles = useVehicleConfig();
  const [scope, setScope] = useState<'all' | 'selected'>('all');
  const [selection, setSelection] = useState<string[]>([]);
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [starting, setStarting] = useState(false);
  const [pending, setDetecting] = useState(false);
  const recalculation = activeImport?.kind === 'recalculation';
  const detecting = pending || recalculation;
  const importing = activeImport !== null;
  const [detection, setDetection] = useState<DetectionResult | null>(null);
  const [awaitingSnapshot, setAwaitingSnapshot] = useState(false);
  const [streamVersion, setStreamVersion] = useState(0);
  const [connection, setConnection] = useState<'live' | 'reconnecting' | 'unavailable'>('live');
  const watched = useRef(new Set<string>());
  const shouldStream = awaitingSnapshot || jobs.data?.some(active) === true;
  const detectionIssues = detection?.vehicles.filter((vehicle) => vehicle.status !== 'completed' && vehicle.status !== 'no_data') ?? [];
  const invalidDateRange = Boolean(fromDate || toDate) && (!fromDate || !toDate || fromDate > toDate);

  useEffect(() => {
    if (!shouldStream) return;

    const source = backendOperations.openTollJobEvents();
    source.onopen = () => setConnection('live');
    source.onerror = () => setConnection(source.readyState === EventSource.CLOSED ? 'unavailable' : 'reconnecting');
    source.addEventListener('jobs', (event: MessageEvent<string>) => {
      void updateJobs(JSON.parse(event.data) as TollJob[], { revalidate: false });
      setAwaitingSnapshot(false);
    });
    return () => source.close();
  }, [shouldStream, streamVersion, updateJobs]);

  useEffect(() => {
    for (const job of jobs.data ?? []) {
      if (!active(job) && watched.current.delete(job.id)) {
        void download(job.id);
        void refreshAllData();
      }
    }
  }, [jobs.data, awaitingSnapshot]);

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (invalidDateRange) return;
    setStarting(true);
    try {
      const result = await backendOperations.startTollJob(scope === 'all' ? 'all' : selection.join(','),
        fromDate && toDate ? { from: fromDate, to: toDate } : undefined);
      watched.current.add(result.id);
      setAwaitingSnapshot(true);
      setStreamVersion((version) => version + 1);
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not start toll calculation.'));
    } finally {
      setStarting(false);
    }
  }

  async function recalculateTrips() {
    if (invalidDateRange) return;
    setDetecting(true);
    setDetection(null);
    try {
      setDetection(await backendOperations.detectTrips({
        vehicles: 'all',
        ...(fromDate && toDate ? { from: fromDate, to: toDate } : {}),
      }));
      void refreshAllData();
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not recalculate trips.'));
    } finally {
      setDetecting(false);
    }
  }

  return (
    <SectionCard title="Processing pipeline">
      <section className="mb-5 space-y-3 border-b border-border pb-5">
        <p className="text-sm text-muted-foreground">Rebuild trips from stored GPS across all vehicles. The selected UTC date range is applied to trip detection and toll calculation.</p>
        <fieldset className="grid gap-3 sm:grid-cols-2">
          <legend className="text-sm font-medium sm:col-span-2">Date range (UTC, optional)</legend>
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">From</span>
            <Input type="date" value={fromDate} max={toDate || undefined} onChange={(event) => setFromDate(event.target.value)} />
          </label>
          <label className="space-y-1 text-sm">
            <span className="text-muted-foreground">To</span>
            <Input type="date" value={toDate} min={fromDate || undefined} onChange={(event) => setToDate(event.target.value)} />
          </label>
          {invalidDateRange && <p className="text-sm text-soft-pink-foreground sm:col-span-2">Choose both dates and make sure the start is not after the end.</p>}
        </fieldset>
        <Button type="button" variant="outline" disabled={detecting || importing || starting || shouldStream || invalidDateRange}
          onClick={() => void recalculateTrips()}>
          {detecting && <LoaderCircle aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" />}
          {detecting ? 'Recalculating trips…' : 'Recalculate all trips'}
        </Button>
        <div className="text-sm text-muted-foreground">
          {detecting && (recalculation && activeImport.detection
            ? <TripProgress counts={activeImport.detection} />
            : <span role="status">Reading stored GPS and saving trips…</span>)}
          {!detecting && detection && <span role="status">{detection.vehicles.length === 0 ? 'No stored GPS data found.' :
            `${formatInteger(detection.total_trips_detected)} trips detected across ${formatInteger(detection.vehicles.length)} vehicles · ${formatInteger(detection.total_inserted)} inserted · ${formatInteger(detection.total_updated)} updated · ${formatInteger(detection.total_trips_saved)} saved${detectionIssues.length ? ` · ${formatInteger(detectionIssues.length)} vehicles with errors` : ''}`}</span>}
        </div>
        {!detecting && detectionIssues.length > 0 && (
          <details className="text-sm text-muted-foreground">
            <summary className="cursor-pointer">View vehicle errors</summary>
            <ul className="mt-1 list-disc pl-5">
              {detectionIssues.map((vehicle) => <li key={vehicle.vehicle_id}>{vehicle.vehicle_id} · {vehicle.details ?? vehicle.status}</li>)}
            </ul>
          </details>
        )}
      </section>
      <form onSubmit={(event) => void run(event)} className="space-y-4">
        <fieldset className="flex flex-wrap gap-4 text-sm">
          <legend className="mb-2 font-medium">Calculate tolls for</legend>
          <label className="flex items-center gap-2">
            <input type="radio" name="toll-scope" checked={scope === 'all'} onChange={() => setScope('all')} /> All vehicles
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" name="toll-scope" checked={scope === 'selected'} onChange={() => setScope('selected')} /> Selected vehicles
          </label>
        </fieldset>
        {scope === 'selected' && (
          <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} rows={2} loadingLabel="Loading vehicles">
            {(rows) => <fieldset className="grid max-h-48 gap-2 overflow-auto sm:grid-cols-2">
              <legend className="mb-2 text-sm font-medium">Vehicles (up to 50)</legend>
              {rows.map((vehicle) => <label key={vehicle.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={selection.includes(vehicle.id)}
                  onChange={(event) => setSelection((previous) => event.target.checked
                    ? [...previous, vehicle.id] : previous.filter((id) => id !== vehicle.id))} />
                {vehicle.name} ({vehicle.id})
              </label>)}
            </fieldset>}
          </DataState>
        )}
        <Button type="submit" disabled={detecting || starting || invalidDateRange || (scope === 'selected' && (!selection.length || selection.length > 50))}>
          {starting && <LoaderCircle aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" />}
          {starting ? 'Queuing…' : 'Calculate tolls'}
        </Button>
      </form>
      <div className="mt-6">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium">Toll processing history</h3>
          <Button type="button" variant="outline" size="sm" onClick={() => {
            void updateJobs();
            if (shouldStream && connection === 'unavailable') setStreamVersion((version) => version + 1);
          }}>Refresh status</Button>
        </div>
        {shouldStream && connection !== 'live' && (
          <p role="status" className="mb-2 text-sm text-muted-foreground">
            {connection === 'reconnecting' ? 'Reconnecting to live job updates…' : 'Live job updates are unavailable. Use Refresh status to check progress.'}
          </p>
        )}
        <DataState data={jobs.data} error={jobs.error} onRetry={() => void jobs.mutate()} rows={2} loadingLabel="Loading toll jobs">
          {(rows) => rows.length === 0 ? <p className="text-sm text-muted-foreground">No toll calculations yet.</p> : (
            <ul className="divide-y">
              {rows.map((job) => (
                <li key={job.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="min-w-0 text-sm">
                    <p className="break-words font-medium">{job.vehicles === 'all' ? 'All vehicles' : job.vehicles}
                      {job.from && job.to ? ` · ${job.from} to ${job.to}` : ''}</p>
                    <p className="text-muted-foreground">{formatInteger(job.processed)} / {formatInteger(job.total)} trips processed · {formatInteger(job.failed)} failed</p>
                    {job.phase === 'checking_boundaries' && (
                      <p className="text-muted-foreground">
                        Checking ticket boundaries · {formatInteger(job.vehicles_checked ?? 0)} / {formatInteger(job.vehicle_total ?? 0)} vehicles checked
                      </p>
                    )}
                    {job.reason && <p className="text-muted-foreground">{job.reason}</p>}
                    {job.tolls_saved !== undefined && <p className="text-muted-foreground">{formatInteger(job.tolls_saved)} tolls saved</p>}
                    {active(job) && <progress className="mt-1 w-full" value={job.processed} max={Math.max(1, job.total)}
                      aria-label="Trips processed" />}
                  </div>
                  <StatusBadge tone={active(job) ? 'blue' : job.failed ? 'peach' : 'mint'}>
                    {active(job) && <LoaderCircle aria-hidden="true" className="size-3 animate-spin motion-reduce:animate-none" />}
                    {labels[job.status]}
                  </StatusBadge>
                  {!active(job) && <Button type="button" variant="outline" size="sm" onClick={() => void download(job.id)}>Download report</Button>}
                </li>
              ))}
            </ul>
          )}
        </DataState>
      </div>
    </SectionCard>
  );
}
