'use client';

import { toast } from 'sonner';
import { backendOperations } from '@/services/http-api';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { Button } from '@/components/ui/button';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useImportJobs } from '@/hooks/use-tolltally';
import { isHttpMode } from '@/services/api';
import { formatBytes, formatDateTime, formatInteger } from '@/lib/format';
import type { ImportJob, ImportKind, ImportState } from '@/types';

const KIND_LABEL: Record<ImportKind, string> = {
  vehicles: 'Vehicles',
  gps: 'GPS',
  trips: 'Trip processing',
  tolls: 'Toll calculation',
};

const STATE_LABEL: Record<ImportState, string> = {
  processing: 'Processing',
  partial: 'Partial',
  completed: 'Completed',
  completed_with_warnings: 'Completed with warnings',
  failed: 'Failed',
};

const STATE_TONE: Record<ImportState, Tone> = {
  processing: 'blue',
  partial: 'peach',
  completed: 'mint',
  completed_with_warnings: 'yellow',
  failed: 'pink',
};

export function ImportHistoryTable() {
  const jobs = useImportJobs();

  return (
    <SectionCard title="Import history" description={isHttpMode ? "Saved import reports and validation issues." : "Recent imports and processing runs, with the issues found in each."}>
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
                    {isHttpMode && <TableHead className="text-right">Inserted</TableHead>}
                    <TableHead className="text-right">{isHttpMode ? 'Duplicates' : 'Trips'}</TableHead>
                    <TableHead className="text-right">{isHttpMode ? 'Rejected' : 'Tolls'}</TableHead>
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
            {job.fileName}{job.fileSizeBytes !== null ? ` · ${formatBytes(job.fileSizeBytes)}` : ''}
          </p>
        </TableCell>
        <TableCell>
          <StatusBadge tone={STATE_TONE[job.state]}>{STATE_LABEL[job.state]}</StatusBadge>
        </TableCell>
        <TableCell className="text-right tabular-nums">
          {formatInteger(counts.validRecords)} / {formatInteger(counts.totalRecords)}
        </TableCell>
        {isHttpMode && <TableCell className="text-right tabular-nums">{formatInteger(job.storedCounts?.inserted ?? null)}</TableCell>}
        <TableCell className="text-right tabular-nums">{formatInteger(isHttpMode ? counts.duplicateRecords : counts.tripsCreated)}</TableCell>
        <TableCell className="text-right tabular-nums">{formatInteger(isHttpMode ? counts.invalidRecords : counts.tollsGenerated)}</TableCell>
        <TableCell className="whitespace-nowrap">{formatDateTime(job.startedAt)}</TableCell>
      </TableRow>
      {job.issues.length > 0 || job.storedCounts ? (
        <TableRow>
          <TableCell colSpan={isHttpMode ? 7 : 6}>
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
                {job.storedCounts ? 'Report details' : `${job.issues.length} ${job.issues.length === 1 ? 'issue' : 'issues'}`}
              </summary>
              {job.storedCounts && <dl className="my-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {([
                  ['Inserted', job.storedCounts.inserted], ['Updated', job.storedCounts.updated],
                  ['Already present', job.storedCounts.alreadyPresent], ['Write errors', job.storedCounts.writeErrors],
                ] as const).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{formatInteger(value ?? null)}</dd></div>)}
                <div className="col-span-2"><dt>Completed</dt><dd>{formatDateTime(job.finishedAt)}</dd></div>
                <div className="col-span-2"><dt>Report ID</dt><dd className="break-all">{job.id}</dd></div>
              </dl>}
              <ul className="mt-2 list-disc space-y-1 pl-5">
                {job.issues.map((issue) => (
                  <li key={issue.id}>
                    {issue.line !== null ? `Line ${issue.line}: ` : ''}
                    {issue.message}
                  </li>
                ))}
              </ul>
            </details>
            {isHttpMode && job.state !== 'processing' && (
              <Button variant="outline" size="sm" className="mt-2" onClick={() => {
                void backendOperations.downloadImportReport(job.id)
                  .then((blob) => downloadBlob(blob, job.kind + '-import-result.csv'))
                  .catch((error) => toast.error(getErrorMessage(error, 'Could not download the report.')));
              }}>Download report</Button>
            )}
          </TableCell>
        </TableRow>
      ) : null}
    </>
  );
}
