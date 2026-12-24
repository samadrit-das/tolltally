'use client';

import dynamic from 'next/dynamic';
import { Info } from 'lucide-react';
import { DataState } from '@/components/shared/data-state';
import { PageHeader } from '@/components/shared/ui-kit';
import { useFleetSummary } from '@/hooks/use-tolltally';
import { formatCurrency, formatInteger } from '@/lib/format';
import type { FleetSummary } from '@/types';

const DashboardDetails = dynamic(() => import('./dashboard-details').then((module) => module.DashboardDetails), { ssr: false });

const { format: formatCount } = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 2,
});

export function DashboardView({ initial }: { initial?: FleetSummary }) {
  const summary = useFleetSummary(initial);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        description="Toll spend, crossings, and fleet activity for the selected period."
      />

      <aside role="status" className="flex items-center gap-2 rounded-2xl border border-soft-yellow-foreground/20 bg-soft-yellow px-4 py-3 text-soft-yellow-foreground">
        <Info aria-hidden className="size-4 shrink-0" />
        <p className="text-sm font-semibold">TollMatch is not ready yet.</p>
      </aside>

      <DataState data={summary.data} error={summary.error} onRetry={() => void summary.mutate()} rows={2} loadingLabel="Loading fleet metrics">
        {(fleet) => <FleetMetrics fleet={fleet} />}
      </DataState>
      {(summary.data || summary.error) && <DashboardDetails />}
    </div>
  );
}

function FleetMetrics({ fleet }: { fleet: FleetSummary }) {
  const metrics = [
    ['Vehicles', formatCount(fleet.totalVehicles)],
    ['Total Tolls', formatCount(fleet.totalTolls)],
    ['High Tolls', formatCount(fleet.highCostTolls)],
    ['Trips', formatInteger(fleet.totalTrips)],
    ['Toll Trips', formatCount(fleet.tollTrips)],
    ['Toll spend', formatCurrency(fleet.totalTollExpense, fleet.currency, fleet.costs)],
  ];

  return (
    <section aria-label="Key metrics" className="rounded-2xl border bg-card px-5 py-5 text-card-foreground">
      <dl className="grid divide-y divide-border sm:grid-cols-3 lg:grid-cols-6 lg:divide-x lg:divide-y-0">
        {metrics.map(([label, value]) => (
          <div key={label} className="flex min-h-[5.5rem] flex-col justify-center gap-1 px-2 py-2 text-center">
            <dt className="text-sm text-muted-foreground lg:text-lg">{label}</dt>
            <dd className="order-first text-2xl font-bold tabular-nums xl:text-3xl">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
