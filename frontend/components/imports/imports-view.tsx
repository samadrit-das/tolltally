'use client';

import { useEffect, useState } from 'react';
import { PageHeader } from '@/components/shared/ui-kit';
import { refreshAllData } from '@/hooks/use-tolltally';
import { isHttpMode } from '@/services/api';
import { backendOperations, type ActiveImport } from '@/services/http-api';
import { ImportHistoryTable } from './import-history-table';
import { ImportUploadCard } from './import-upload-card';
import { ProcessingPipeline } from './processing-pipeline';
import { LiveProcessingPipeline } from './live-processing-pipeline';

export function ImportsView() {
  const [activeImport, setActiveImport] = useState<ActiveImport | null>(null);

  useEffect(() => {
    if (!isHttpMode) return;
    const source = backendOperations.openImportEvents();
    let previous: ActiveImport | null = null;
    source.addEventListener('import-progress', (event: MessageEvent<string>) => {
      const current = JSON.parse(event.data) as ActiveImport | null;
      if (previous && current?.id !== previous.id) void refreshAllData();
      previous = current;
      setActiveImport(current);
    });
    return () => source.close();
  }, []);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Data Imports"
        description="Upload vehicle and GPS files, then run processing to derive trips and toll transactions."
      />

      <div className="grid gap-6 lg:grid-cols-2">
        <ImportUploadCard
          kind="vehicles"
          activeImport={activeImport}
          title="Vehicle file"
          description={isHttpMode ? 'CSV with vehicle IDs and their TollGuru vehicle configuration.' : 'CSV with unit name, vehicle type, axles, size class, length, and transponder ID.'}
          onImported={() => void refreshAllData()}
        />
        <ImportUploadCard
          kind="gps"
          activeImport={activeImport}
          title="GPS file"
          description={`${isHttpMode ? 'Parquet' : 'CSV'} with vehicle ID, timestamp, latitude, and longitude for each position fix.`}
          onImported={() => void refreshAllData()}
        />
      </div>

      {isHttpMode ? <LiveProcessingPipeline activeImport={activeImport} /> : <ProcessingPipeline />}

      <ImportHistoryTable />
    </div>
  );
}
