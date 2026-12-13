'use client';

import { useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import { SectionCard } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { refreshAllData } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { api, isHttpMode } from '@/services/api';
import { backendOperations } from '@/services/http-api';
import type { ImportKind, ImportResult } from '@/types';

type UploadKind = Extract<ImportKind, 'vehicles' | 'gps'>;

interface ImportUploadCardProps {
  kind: UploadKind;
  title: string;
  description: string;
  onImported: (result: ImportResult) => void;
}

const UPLOADERS: Record<UploadKind, (file: File) => Promise<ImportResult>> = {
  vehicles: (file) => api.importVehicles(file),
  gps: (file) => api.importGps(file),
};

export function ImportUploadCard({ kind, title, description, onImported }: ImportUploadCardProps) {
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [serverPath, setServerPath] = useState(false);
  const inputId = `${kind}-file`;
  const extension = isHttpMode && kind === 'gps' ? 'parquet' : 'csv';

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    if (!serverPath && !file) return;

    setUploading(true);
    try {
      const values = new FormData(form);
      const batchSize = String(values.get('batch-size') ?? '');
      const result = serverPath ? await backendOperations.importServerFile(kind, {
        file_path: String(values.get('file-path')).trim(),
        vehicle_id: String(values.get('vehicle-id') ?? '').trim() || undefined,
        batch_size: batchSize ? Number(batchSize) : undefined,
      }) : await UPLOADERS[kind](file!);
      const { counts, state, fileName } = result.job;
      const message = `${fileName}: ${counts.validRecords} processed, ${counts.invalidRecords} rejected.`;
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
        <Button type="submit" disabled={(!serverPath && !file) || uploading}>
          {uploading ? 'Importing…' : 'Import file'}
        </Button>
      </form>
    </SectionCard>
  );
}
