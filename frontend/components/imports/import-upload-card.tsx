'use client';

import { useState, type FormEvent } from 'react';
import { LoaderCircle } from 'lucide-react';
import { toast } from 'sonner';
import { SectionCard } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Progress } from '@/components/ui/progress';
import { refreshAllData } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { formatInteger } from '@/lib/format';
import { api, isHttpMode } from '@/services/api';
import type { UploadProgressCallback } from '@/services/contract';
import { backendOperations, type ActiveImport } from '@/services/http-api';
import type { ImportKind, ImportResult } from '@/types';
import { TripProgress } from './trip-progress';

type UploadKind = Extract<ImportKind, 'vehicles' | 'gps'>;

interface ImportUploadCardProps {
  kind: UploadKind;
  activeImport: ActiveImport | null;
  title: string;
  description: string;
  onImported: (result: ImportResult) => void;
}

const UPLOADERS: Record<UploadKind, (file: File, onProgress: UploadProgressCallback) => Promise<ImportResult>> = {
  vehicles: (file, onProgress) => api.importVehicles(file, onProgress),
  gps: (file, onProgress) => api.importGps(file, onProgress),
};

export function ImportUploadCard({ kind, activeImport, title, description, onImported }: ImportUploadCardProps) {
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadPercent, setUploadPercent] = useState<number | null>(0);
  const [serverPath, setServerPath] = useState(false);
  const inputId = `${kind}-file`;
  const extension = isHttpMode && kind === 'gps' ? 'parquet' : 'csv';
  const hasUpload = isHttpMode && !serverPath;
  const processing = uploading && (!hasUpload || uploadPercent === 100);
  const fileLabel = kind === 'gps' ? 'GPS file' : 'vehicle file';
  const progress = activeImport?.kind === kind ? activeImport : null;
  const stageLabel = progress?.stage === 'detecting' ? 'Detecting trips…'
    : progress?.stage === 'saving' ? 'Saving to MongoDB…'
    : progress ? 'Validating file…' : `Processing ${fileLabel}…`;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    if (uploading || activeImport || (!serverPath && !file)) return;

    setUploadPercent(0);
    setUploading(true);
    try {
      const values = new FormData(form);
      const batchSize = String(values.get('batch-size') ?? '');
      const result = serverPath ? await backendOperations.importServerFile(kind, {
        file_path: String(values.get('file-path')).trim(),
        vehicle_id: String(values.get('vehicle-id') ?? '').trim() || undefined,
        batch_size: batchSize ? Number(batchSize) : undefined,
      }) : await UPLOADERS[kind](file!, setUploadPercent);
      const { counts, state, fileName, storedCounts } = result.job;
      const written = storedCounts ? `${formatInteger(storedCounts.inserted ?? 0)} inserted, ${formatInteger(storedCounts.updated ?? 0)} updated, ${formatInteger(storedCounts.alreadyPresent ?? 0)} already in MongoDB` : `${formatInteger(counts.validRecords)} processed`;
      const trips = kind === 'gps' && storedCounts?.tripsDetected != null
        ? ` ${formatInteger(storedCounts.tripsDetected)} trips detected · ${formatInteger(storedCounts.tripsInserted ?? 0)} inserted · ${formatInteger(storedCounts.tripsUpdated ?? 0)} updated.`
        : '';
      const message = `${fileName}: ${written}, ${formatInteger(counts.invalidRecords)} rejected.${trips}`;
      if (state === 'failed') toast.error(result.job.issues[0]?.message ?? message);
      else if (state === 'partial' || state === 'completed_with_warnings') toast.warning(message);
      else toast.success(message);
      onImported(result);
      if (isHttpMode) {
        try {
          downloadBlob(await backendOperations.downloadImportReport(result.job.id), kind + '-import-result.csv');
        } catch (error) {
          toast.error(getErrorMessage(error, 'Could not download the import report. Open Import history to retry.'));
        }
      }
      setFile(null);
      form.reset();
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not import this file.'));
      if (isHttpMode) void refreshAllData();
    } finally {
      setUploading(false);
    }
  }

  return (
    <SectionCard title={title} description={description}>
      <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
        {isHttpMode && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={serverPath} disabled={uploading} onChange={(event) => {
              setServerPath(event.target.checked);
              setFile(null);
            }} /> Use a file on the server
          </label>
        )}
        {serverPath ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor={`${inputId}-path`}>Path inside the server import directory</Label>
              <Input required id={`${inputId}-path`} name="file-path" placeholder={kind === 'gps' ? 'gps.parquet' : 'vehicles.csv'} />
            </div>
            <div className="space-y-1">
              <Label htmlFor={`${inputId}-vehicle`}>Vehicle ID (optional)</Label>
              <Input id={`${inputId}-vehicle`} name="vehicle-id" />
            </div>
            <div className="space-y-1">
              <Label htmlFor={`${inputId}-batch`}>Batch size (optional)</Label>
              <Input id={`${inputId}-batch`} name="batch-size" type="number" min={1} max={2000} placeholder="500" />
            </div>
          </div>
        ) : <div className="space-y-2">
          <Label htmlFor={inputId}>Choose a {extension === 'csv' ? 'CSV' : 'Parquet'} file</Label>
          <Input
            id={inputId}
            type="file"
            accept={extension === 'csv' ? '.csv,text/csv' : '.parquet'}
            disabled={uploading}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </div>}
        <Button type="submit" disabled={(!serverPath && !file) || uploading || activeImport !== null}>
          {uploading || progress ? 'Importing…' : 'Import file'}
        </Button>
        {(uploading || progress) && (
          <div className="space-y-2 text-sm">
            <div className="flex items-center justify-between gap-3">
              <span role="status" className="flex items-center gap-2">
                <LoaderCircle aria-hidden="true" className="size-4 animate-spin motion-reduce:animate-none" />
                {processing || progress ? stageLabel : `Uploading ${fileLabel}…`}
              </span>
              {uploading && hasUpload && uploadPercent !== null && (
                <span className="text-muted-foreground tabular-nums">
                  {processing ? '100% uploaded' : `${uploadPercent}%`}
                </span>
              )}
            </div>
            {uploading && hasUpload && uploadPercent !== null && !progress?.detection && (
              <Progress value={uploadPercent} aria-label={`${fileLabel} upload progress`} />
            )}
            {progress && <div className="space-y-1 text-muted-foreground">
              <p className="break-all">{progress.file}</p>
              <p className="tabular-nums">{kind === 'gps' && 'GPS rows · '}{formatInteger(progress.inserted)} inserted · {formatInteger(progress.updated)} updated · {formatInteger(progress.alreadyPresent)} already in MongoDB</p>
              {progress.detection ? <TripProgress counts={progress.detection} />
                : progress.stage === 'detecting' && <p>{formatInteger(progress.tripsSaved)} trips saved</p>}
            </div>}
          </div>
        )}
      </form>
    </SectionCard>
  );
}
