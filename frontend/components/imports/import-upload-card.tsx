'use client';

import { useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import { SectionCard } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { getErrorMessage } from '@/lib/errors';
import { api } from '@/services/api';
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
  const inputId = `${kind}-file`;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return;

    setUploading(true);
    try {
      const result = await UPLOADERS[kind](file);
      const { counts } = result.job;
      toast.success(`${file.name} imported: ${counts.validRecords} valid, ${counts.invalidRecords} invalid records.`);
      onImported(result);
      setFile(null);
      event.currentTarget.reset();
    } catch (error) {
      toast.error(getErrorMessage(error, `Could not import ${file.name}.`));
    } finally {
      setUploading(false);
    }
  }

  return (
    <SectionCard title={title} description={description}>
      <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
        <div className="space-y-2">
          <Label htmlFor={inputId}>Choose a CSV file</Label>
          <Input
            id={inputId}
            type="file"
            accept=".csv,text/csv"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </div>
        <Button type="submit" disabled={!file || uploading}>
          {uploading ? 'Importing…' : 'Import file'}
        </Button>
      </form>
    </SectionCard>
  );
}
