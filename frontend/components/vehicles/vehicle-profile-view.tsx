'use client';

import { ArrowLeft, CalendarDays, CircleDollarSign, Navigation, Pencil, Receipt, Route } from 'lucide-react';
import Link from 'next/link';
import { useState } from 'react';
import useSWR from 'swr';
import { DateRangeSelector } from '@/components/explorer/date-range-selector';
import { ExplorerTree, formatKnownTotals } from '@/components/explorer/explorer-tree';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, KpiCard, PageHeader, SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { TripDetailPanel } from '@/components/trips/trip-detail-panel';
import { Button, buttonVariants } from '@/components/ui/button';
import { formatCurrency, formatDateTime, formatInteger, formatKm } from '@/lib/format';
import { isHttpMode } from '@/services/api';
import { vehicleName, type ExplorerWindow } from '@/services/explorer-models';
import { explorerApi } from '@/services/http-api';
import { VehicleDailyCharts, VehicleTripCostChart } from './vehicle-charts';
import { VehicleEditDrawer } from './vehicle-edit-drawer';
import { VehicleVisual } from './vehicle-visual';

export function VehicleProfileView({ vehicleId }: { vehicleId: string }) {
  const [window, setWindow] = useState<ExplorerWindow>({});
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState(false);
  const [tripId, setTripId] = useState<string | null>(null);
  const config = useSWR(isHttpMode ? ['vehicle-config-detail', vehicleId] : null, () => explorerApi.vehicle(vehicleId));
  const overview = useSWR(config.data ? ['vehicle-overview', vehicleId, window] : null, () => explorerApi.overview(vehicleId, window));
  const dates = useSWR(config.data ? ['explorer-dates', vehicleId, window, page] : null, () => explorerApi.dates(window, page, vehicleId));

  return <div className="mx-auto max-w-7xl space-y-5">
    <PageHeader title="Vehicle 360°" actions={<Link className={buttonVariants({ variant: 'outline' })} href="/vehicles"><ArrowLeft aria-hidden /> Vehicle Settings</Link>} />
    {!isHttpMode ? <EmptyState title="Vehicle 360° requires live data" /> : <DataState data={config.data} error={config.error} onRetry={() => void config.mutate()} loadingLabel="Loading vehicle profile">
      {(vehicle) => <>
        <section className="surface-card grid items-center gap-5 rounded-2xl border bg-card p-5 lg:grid-cols-[1.1fr_1fr] lg:p-7">
          <div className="min-w-0 space-y-4">
            <div>
              <h2 className="break-words text-3xl font-semibold tracking-tight">{vehicleName(vehicle)}</h2>
              {vehicleName(vehicle) !== vehicleId && <p className="break-all font-mono text-sm text-muted-foreground">{vehicleId}</p>}
            </div>
            <div className="flex flex-wrap gap-2">
              <StatusBadge tone="blue">{vehicle.vehicle_type || 'Type unavailable'}</StatusBadge>
              <StatusBadge tone="mint">{vehicle.axle_count ? `${vehicle.axle_count} axles` : 'Axles unavailable'}</StatusBadge>
            </div>
            <dl className="grid gap-2 text-sm text-muted-foreground">
              <div><dt className="inline">TollGuru class </dt><dd className="inline font-medium text-foreground">{vehicle.tollguru_type ?? vehicle.vehicle_class ?? 'Unavailable'}</dd></div>
              <div><dt className="inline">Last GPS activity </dt><dd className="inline font-medium text-foreground">{formatDateTime(vehicle.latest_gps_timestamp ?? null)}</dd></div>
              {vehicle.license_plate && <div><dt className="inline">License plate </dt><dd className="inline font-medium text-foreground">{vehicle.license_plate}</dd></div>}
            </dl>
            {vehicle.description && <p className="text-sm text-muted-foreground">{vehicle.description}</p>}
            <Button variant="outline" onClick={() => setEditing(true)}><Pencil aria-hidden /> Edit Vehicle</Button>
          </div>
          <VehicleVisual vehicle={vehicle} />
        </section>
        <DateRangeSelector optional onApply={(value) => { setWindow(value); setPage(1); }} />
        <DataState data={overview.data} error={overview.error} onRetry={() => void overview.mutate()} loadingLabel="Loading vehicle metrics">
          {({ metrics, active_dates }) => <section aria-label="Vehicle performance" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <KpiCard label="Total trips" value={formatInteger(metrics.trip_count)} icon={Route} />
            <KpiCard label="Distance traveled" value={formatKm(metrics.distance_km)} icon={Navigation} tone="mint" />
            <KpiCard label="Recorded toll transactions" value={formatInteger(metrics.toll_count)} icon={Receipt} tone="lavender" />
            <KpiCard label="Known toll cost" value={formatKnownTotals(metrics)} hint={metrics.unpriced_trips ? `${metrics.unpriced_trips} unpriced trips` : undefined} icon={CircleDollarSign} tone="mint" wrapValue />
            <KpiCard label="Average toll cost per trip" value={metrics.average_costs.map((row) => formatCurrency(row.cost, row.currency)).join(' · ') || (!metrics.totals_by_currency.length && metrics.currency_neutral_zero_trips ? '0.00' : '—')} hint="Completed trips with comparable prices" icon={Receipt} tone="peach" wrapValue />
            <KpiCard label="Active travel dates" value={formatInteger(active_dates)} icon={CalendarDays} tone="blue" />
          </section>}
        </DataState>
        <DataState data={dates.data} error={dates.error} onRetry={() => void dates.mutate()} loadingLabel="Loading travel dates">
          {(rows) => <>
            <SectionCard title="Trip history" description="Expand a UTC date to view trips and their routes.">
              <ExplorerTree rows={rows} vehicleId={vehicleId} onTrip={setTripId} onPage={setPage} />
            </SectionCard>
            {rows.items.length > 0 && <VehicleDailyCharts dates={rows.items} />}
          </>}
        </DataState>
        <VehicleTripCostChart key={JSON.stringify(window)} vehicleId={vehicleId} window={window} />
        {editing && <VehicleEditDrawer vehicleId={vehicleId} onClose={() => setEditing(false)} />}
        <TripDetailPanel tripId={tripId} onClose={() => setTripId(null)} />
      </>}
    </DataState>}
  </div>;
}
