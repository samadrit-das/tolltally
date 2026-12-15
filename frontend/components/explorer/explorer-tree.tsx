'use client';

import { CalendarDays, ChevronRight, Route, Truck } from 'lucide-react';
import Link from 'next/link';
import { useId, useState, type ReactNode } from 'react';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, Pagination, StatusBadge } from '@/components/shared/ui-kit';
import { formatCurrency, formatDateKey, formatDuration, formatInteger, formatKm, formatTime } from '@/lib/format';
import { knownTripCosts, vehicleName, type ExplorerDate, type ExplorerMetrics, type ExplorerWindow } from '@/services/explorer-models';
import { explorerApi } from '@/services/http-api';
import type { ApiPage } from '@/services/http-models';
import type { Trip } from '@/types';

export function formatKnownTotals(metrics: ExplorerMetrics) {
  if (metrics.totals_by_currency.length) {
    return metrics.totals_by_currency.map((row) => formatCurrency(row.cost, row.currency)).join(' · ');
  }
  return metrics.currency_neutral_zero_trips ? '0.00' : '—';
}

export function ExplorerTotals({ metrics, showVehicles = false }: { metrics: ExplorerMetrics; showVehicles?: boolean }) {
  const total = formatKnownTotals(metrics);
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums text-muted-foreground">
      {showVehicles && <span>{formatInteger(metrics.vehicle_count)} vehicles</span>}
      <span>{formatInteger(metrics.trip_count)} trips</span><span>{formatKm(metrics.distance_km)}</span>
      <span>{formatInteger(metrics.toll_count)} recorded tolls</span>
      <strong className="font-medium text-foreground">{total === '—' ? 'Cost unavailable' : `${total}${metrics.unpriced_trips ? ' known' : ''}`}</strong>
      {metrics.unpriced_trips > 0 && <StatusBadge tone="yellow">{metrics.unpriced_trips} unpriced</StatusBadge>}
    </span>
  );
}

function Branch({ label, icon, summary, initiallyOpen = false, children }: { label: string; icon: ReactNode; summary: ReactNode; initiallyOpen?: boolean; children: ReactNode }) {
  const id = useId();
  const [state, setState] = useState({ open: initiallyOpen, loaded: initiallyOpen });
  return (
    <li className="min-w-0">
      <button type="button" aria-expanded={state.open} aria-controls={id} onClick={() => setState(({ open }) => ({ open: !open, loaded: true }))}
        className="group flex w-full items-start gap-2 rounded-lg border bg-card px-3 py-3 text-left hover:bg-secondary/60 focus-visible:outline-2 focus-visible:outline-ring sm:gap-3">
        <ChevronRight aria-hidden className="mt-1 size-4 shrink-0 text-muted-foreground transition-transform group-aria-expanded:rotate-90 motion-reduce:transition-none" />
        <span className="mt-0.5 shrink-0 text-primary">{icon}</span>
        <span className="min-w-0 space-y-1.5"><span className="block break-words text-sm font-semibold">{label}</span>{summary}</span>
      </button>
      <div id={id} inert={!state.open} className={`grid transition-[grid-template-rows] duration-200 motion-reduce:transition-none ${state.open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'}`}>
        <div className="overflow-hidden">
          {state.loaded && <div className="ml-3 border-l-2 border-border py-2 pl-2 sm:ml-6 sm:pl-4">{children}</div>}
        </div>
      </div>
    </li>
  );
}

const STATUS = { completed: 'Completed', detected: 'Pricing pending', processing_failed: 'Calculation failed', flagged: 'Flagged' } as const;

export function tripCostLabel(trip: Trip) {
  if (trip.status === 'completed' && trip.tollCount === 0) {
    return `No tolls detected — ${trip.currency ? formatCurrency(0, trip.currency) : '$0.00'}`;
  }
  const costs = knownTripCosts(trip);
  return costs.length ? costs.map((row) => formatCurrency(row.cost, row.currency)).join(' · ') : 'Cost unavailable';
}

function TripRow({ trip, number, onTrip }: { trip: Trip; number: number; onTrip: (id: string) => void }) {
  const label = `Trip ${trip.tripNumber ?? number}`;
  return (
    <li>
      <Link href={`/trips/${encodeURIComponent(trip.id)}`} onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        onTrip(trip.id);
      }} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card p-3 hover:border-primary/40 hover:bg-soft-blue/30 focus-visible:outline-2 focus-visible:outline-ring">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <Route aria-hidden className="mt-0.5 size-4 shrink-0 text-primary" />
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2"><span className="text-sm font-semibold">{label}</span>
              <StatusBadge tone={trip.status === 'completed' ? 'mint' : trip.status === 'processing_failed' ? 'pink' : 'neutral'}>{STATUS[trip.status]}</StatusBadge>
              {trip.pricingStale && <StatusBadge tone="yellow">Pricing may be stale</StatusBadge>}
            </div>
            <p className="text-xs text-muted-foreground">{formatTime(trip.startTime)}–{formatTime(trip.endTime)} · {formatDuration(trip.durationMinutes)} · {formatKm(trip.distanceKm)} · {trip.tollCount === null ? 'Toll count unavailable' : `${trip.tollCount} tolls`}</p>
          </div>
        </div>
        <div className="space-y-1 pl-7 text-sm font-medium tabular-nums sm:pl-0 sm:text-right">
          <p>{tripCostLabel(trip)}</p>
          {trip.priceRange && <p className="text-xs font-normal text-muted-foreground">Min–max {formatCurrency(trip.priceRange.min, trip.priceRange.currency)}–{formatCurrency(trip.priceRange.max, trip.priceRange.currency)}</p>}
        </div>
      </Link>
    </li>
  );
}

export function TripRows({ vehicleId, window, onTrip }: { vehicleId: string; window: ExplorerWindow; onTrip: (id: string) => void }) {
  const [page, setPage] = useState(1);
  const trips = useSWR(['explorer-trips', vehicleId, window, page], () => explorerApi.trips(vehicleId, window, page));
  return <DataState data={trips.data} error={trips.error} onRetry={() => void trips.mutate()} loadingLabel="Loading trips">
    {(rows) => rows.items.length ? <>
      <ul className="space-y-2">{rows.items.map((trip, index) => <TripRow key={trip.id} trip={trip} number={(page - 1) * rows.pageSize + index + 1} onTrip={onTrip} />)}</ul>
      {rows.pageCount > 1 && <Pagination page={page} pageCount={rows.pageCount} total={rows.total} onPageChange={setPage} />}
    </> : <EmptyState title="No trips in this period" />}
  </DataState>;
}

function DateVehicles({ date, onTrip }: { date: string; onTrip: (id: string) => void }) {
  const [page, setPage] = useState(1);
  const vehicles = useSWR(['explorer-date-vehicles', date, page], () => explorerApi.dateVehicles(date, page));
  return <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} loadingLabel="Loading active vehicles">
    {(rows) => <>
      {rows.items.length ? <ul className="space-y-2">{rows.items.map(({ vehicle_id, vehicle, metrics }) => (
        <Branch key={vehicle_id} label={vehicle && vehicleName(vehicle) !== vehicle_id ? `${vehicleName(vehicle)} · ${vehicle_id}` : `Vehicle ${vehicle_id}`} icon={<Truck aria-hidden className="size-4" />}
          summary={<><span className="block text-xs text-muted-foreground">{vehicle?.vehicle_type || 'Class unavailable'}</span><ExplorerTotals metrics={metrics} /></>}>
          <TripRows vehicleId={vehicle_id} window={{ from: date, to: date }} onTrip={onTrip} />
        </Branch>
      ))}</ul> : <EmptyState title="No vehicles active on this date" />}
      {rows.total > rows.limit && <Pagination page={rows.page} pageCount={Math.ceil(rows.total / rows.limit)} total={rows.total} onPageChange={setPage} />}
    </>}
  </DataState>;
}

export function ExplorerTree({ rows, vehicleId, onTrip, onPage }: { rows: ApiPage<ExplorerDate>; vehicleId?: string; onTrip: (id: string) => void; onPage: (page: number) => void }) {
  return rows.items.length ? <>
    <ul className="space-y-2" aria-label={vehicleId ? 'Travel dates and trips' : 'Dates, vehicles, and trips'}>
      {rows.items.map(({ date, metrics }, index) => (
        <Branch key={date} label={formatDateKey(date)} icon={<CalendarDays aria-hidden className="size-4" />}
          initiallyOpen={index === 0 && rows.items.length === 1} summary={<ExplorerTotals metrics={metrics} showVehicles={!vehicleId} />}>
          {vehicleId ? <TripRows vehicleId={vehicleId} window={{ from: date, to: date }} onTrip={onTrip} /> : <DateVehicles date={date} onTrip={onTrip} />}
        </Branch>
      ))}
    </ul>
    {rows.total > rows.limit && <Pagination page={rows.page} pageCount={Math.ceil(rows.total / rows.limit)} total={rows.total} onPageChange={onPage} />}
  </> : <EmptyState title="No trips in this period" description="Select a different date or range." />;
}
