"use client";

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { refreshAllData, useVehicleConfig } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { backendOperations, type TollJob } from '@/services/http-api';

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

export function LiveProcessingPipeline() {
  const jobs = useSWR('toll-jobs', backendOperations.getTollJobs, { refreshInterval: 2500 });
  const vehicles = useVehicleConfig();
  const [scope, setScope] = useState<'all' | 'selected'>('all');
  const [selection, setSelection] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const watched = useRef(new Set<string>());

  useEffect(() => {
    for (const job of jobs.data ?? []) {
      if (!active(job) && watched.current.delete(job.id)) {
        void download(job.id);
        void refreshAllData();
      }
    }
  }, [jobs.data]);

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setStarting(true);
    try {
      const result = await backendOperations.startTollJob(scope === 'all' ? 'all' : selection.join(','));
      watched.current.add(result.id);
      void jobs.mutate();
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not start toll calculation.'));
    } finally {
      setStarting(false);
    }
  }

  return (
    <SectionCard title="Processing pipeline" description="Calculate tolls in the background for trips saved during GPS import.">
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
        <Button type="submit" disabled={starting || (scope === 'selected' && (!selection.length || selection.length > 50))}>
          {starting ? 'Queuing?' : 'Calculate tolls'}
        </Button>
      </form>
      <div className="mt-6">
        <h3 className="mb-2 text-sm font-medium">Toll processing history</h3>
        <DataState data={jobs.data} error={jobs.error} onRetry={() => void jobs.mutate()} rows={2} loadingLabel="Loading toll jobs">
          {(rows) => rows.length === 0 ? <p className="text-sm text-muted-foreground">No toll calculations yet.</p> : (
            <ul className="divide-y">
              {rows.map((job) => (
                <li key={job.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="min-w-0 text-sm">
                    <p className="break-words font-medium">{job.vehicles === 'all' ? 'All vehicles' : job.vehicles}</p>
                    <p className="text-muted-foreground">{job.processed} / {job.total} trips processed ? {job.failed} failed</p>
                    {active(job) && <progress className="mt-1 w-full" value={job.processed} max={Math.max(1, job.total)}
                      aria-label="Trips processed" />}
                  </div>
                  <StatusBadge tone={active(job) ? 'blue' : job.failed ? 'peach' : 'mint'}>{labels[job.status]}</StatusBadge>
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
