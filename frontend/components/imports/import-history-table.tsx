'use client';

import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useImportJobs } from '@/hooks/use-tolltally';
import { formatBytes, formatDateTime, formatInteger } from '@/lib/format';
import type { ImportJob, ImportKind, ImportState } from '@/types';

const KIND_LABEL: Record<ImportKind, string> = {
  vehicles: 'Vehicles',
  gps: 'GPS',
  trips: 'Trip processing',
  tolls: 'Toll calculation',
};

const STATE_LABEL: Record<ImportState, string> = {
  completed: 'Completed',
  completed_with_warnings: 'Completed with warnings',
  failed: 'Failed',
};

const STATE_TONE: Record<ImportState, Tone> = {
  completed: 'mint',
  completed_with_warnings: 'yellow',
  failed: 'pink',
};

export function ImportHistoryTable() {
  const jobs = useImportJobs();

  return (
    <SectionCard title="Import history" description="Recent imports and processing runs, with the issues found in each.">
      <DataState data={jobs.data} error={jobs.error} onRetry={() => void jobs.mutate()} rows={4} loadingLabel="Loading import history">
        {(list) =>
          list.length === 0 ? (
            <EmptyState title="No imports yet" description="Upload a vehicle or GPS file to begin." />
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Job</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Valid / total</TableHead>
                    <TableHead className="text-right">Trips</TableHead>
                    <TableHead className="text-right">Tolls</TableHead>
                    <TableHead>Started</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {list.map((job) => (
                    <ImportRow key={job.id} job={job} />
                  ))}
                </TableBody>
              </Table>
            </div>
          )
        }
      </DataState>
    </SectionCard>
  );
}

function ImportRow({ job }: { job: ImportJob }) {
  const { counts } = job;
  return (
    <>
      <TableRow>
        <TableCell>
          <p className="font-medium">{job.isDemo ? `${KIND_LABEL[job.kind]} (demo)` : KIND_LABEL[job.kind]}</p>
          <p className="text-xs text-muted-foreground">
            {job.fileName} · {formatBytes(job.fileSizeBytes)}
          </p>
        </TableCell>
        <TableCell>
          <StatusBadge tone={STATE_TONE[job.state]}>{STATE_LABEL[job.state]}</StatusBadge>
        </TableCell>
        <TableCell className="text-right tabular-nums">
          {formatInteger(counts.validRecords)} / {formatInteger(counts.totalRecords)}
        </TableCell>
        <TableCell className="text-right tabular-nums">{formatInteger(counts.tripsCreated)}</TableCell>
        <TableCell className="text-right tabular-nums">{formatInteger(counts.tollsGenerated)}</TableCell>
        <TableCell className="whitespace-nowrap">{formatDateTime(job.startedAt)}</TableCell>
      </TableRow>
      {job.issues.length > 0 ? (
        <TableRow>
          <TableCell colSpan={6}>
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
                {job.issues.length} {job.issues.length === 1 ? 'issue' : 'issues'}
              </summary>
              <ul className="mt-2 list-disc space-y-1 pl-5">
                {job.issues.map((issue) => (
                  <li key={issue.id}>
                    {issue.line !== null ? `Line ${issue.line}: ` : ''}
                    {issue.message}
                  </li>
                ))}
              </ul>
            </details>
          </TableCell>
        </TableRow>
      ) : null}
    </>
  );
}
