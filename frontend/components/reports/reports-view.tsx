'use client';

import { Download } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { PageHeader, SectionCard } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { DataState } from '@/components/shared/data-state';
import { useDateRange } from '@/hooks/use-date-range';
import { useVehicleConfig } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { api } from '@/services/api';

type ReportKind = 'trips' | 'tolls' | 'daily';

const REPORTS: Array<{ kind: ReportKind; title: string; description: string; fileName: string }> = [
  {
    kind: 'trips',
    title: 'Trips',
    description: 'One row per trip with distance, duration, toll count, cost, GPS quality, and status.',
    fileName: 'tolltally-trips.csv',
  },
  {
    kind: 'tolls',
    title: 'Toll transactions',
    description: 'One row per calculated toll with facility, detection source, rate, and amount.',
    fileName: 'tolltally-tolls.csv',
  },
  {
    kind: 'daily',
    title: 'Daily unit summary',
    description: 'Trips, crossings, distance, and toll expense per unit per day.',
    fileName: 'tolltally-daily-summary.csv',
  },
];

export function ReportsView() {
  const { filters } = useDateRange();
  const vehicles = useVehicleConfig();
  const [vehicleId, setVehicleId] = useState('all');
  const [busy, setBusy] = useState<ReportKind | null>(null);

  const scope = { ...filters, vehicleId: vehicleId === 'all' ? undefined : vehicleId };

  async function download(report: (typeof REPORTS)[number]) {
    setBusy(report.kind);
    try {
      const blob =
        report.kind === 'trips'
          ? await api.exportTrips(scope)
          : report.kind === 'tolls'
            ? await api.exportTolls(scope)
            : await api.exportDailySummary(scope);
      downloadBlob(blob, report.fileName);
    } catch (error) {
      toast.error(getErrorMessage(error, `Could not export ${report.title.toLowerCase()}.`));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Reports"
        description="Export CSV files for the selected reporting period. Downloads use the same date range and filters as the rest of the app."
      />

      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor="report-vehicle" className="text-sm font-medium">
          Unit
        </label>
        <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} rows={1} loadingLabel="Loading units">
          {(list) => (
            <select id="report-vehicle" value={vehicleId} onChange={(event) => setVehicleId(event.target.value)} className={SELECT_CLASS}>
              <option value="all">All units</option>
              {list.map((vehicle) => (
                <option key={vehicle.id} value={vehicle.id}>
                  {vehicle.name}
                </option>
              ))}
            </select>
          )}
        </DataState>
      </div>

      <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
        {REPORTS.map((report) => (
          <SectionCard key={report.kind} title={report.title} description={report.description}>
            <Button variant="outline" onClick={() => void download(report)} disabled={busy !== null}>
              <Download aria-hidden />
              {busy === report.kind ? 'Preparing…' : 'Download CSV'}
            </Button>
          </SectionCard>
        ))}
      </div>
    </div>
  );
}
