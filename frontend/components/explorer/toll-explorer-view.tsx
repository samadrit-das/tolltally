'use client';

import { ArrowLeft, ArrowRight, CalendarDays, Truck } from 'lucide-react';
import Link from 'next/link';
import { useState } from 'react';
import useSWR from 'swr';
import { Button, buttonVariants } from '@/components/ui/button';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, SectionCard } from '@/components/shared/ui-kit';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { VehicleSearch } from '@/components/vehicles/vehicle-search';
import { TripDetailPanel } from '@/components/trips/trip-detail-panel';
import { useDateRange } from '@/hooks/use-date-range';
import { isHttpMode } from '@/services/api';
import { matchesVehicle, vehicleName, type ExplorerWindow } from '@/services/explorer-models';
import { explorerApi } from '@/services/http-api';
import { DateRangeSelector } from './date-range-selector';
import { ExplorerTotals, ExplorerTree } from './explorer-tree';

const MODES = [
  { id: 'date', label: 'Explore by Date', detail: 'Select a date or date range to explore vehicles, trips, routes, and toll expenses.', icon: CalendarDays, tone: 'bg-soft-blue text-soft-blue-foreground' },
  { id: 'vehicle', label: 'Explore by Vehicle', detail: 'Select a vehicle to explore its trip history, travel dates, and toll transactions.', icon: Truck, tone: 'bg-soft-mint text-soft-mint-foreground' },
] as const;
type Mode = typeof MODES[number]['id'];

function VehicleSelector({ value, onSelect }: { value: string; onSelect: (id: string) => void }) {
  const list = useSWR('vehicle-config-list', explorerApi.vehicles);
  const [search, setSearch] = useState('');
  return <SectionCard title="Select a vehicle">
    <VehicleSearch value={search} controls="explorer-vehicle" onChange={setSearch} />
    <div className="mt-3">
      <DataState data={list.data} error={list.error} onRetry={() => void list.mutate()} loadingLabel="Loading vehicles">
        {(rows) => {
          const matches = rows.filter((vehicle) => matchesVehicle(vehicle, search));
          const selected = rows.find((row) => row.vehicle_id === value);
          return <>
            <label className="sr-only" htmlFor="explorer-vehicle">Vehicle</label>
            <select id="explorer-vehicle" className={`${SELECT_CLASS} w-full sm:max-w-md`} value={value} onChange={(event) => onSelect(event.target.value)}>
              <option value="">Choose a vehicle</option>
              {selected && !matches.includes(selected) && <option value={selected.vehicle_id}>{vehicleName(selected)}</option>}
              {matches.map((vehicle) => <option key={vehicle.vehicle_id} value={vehicle.vehicle_id}>
                {[vehicleName(vehicle), vehicleName(vehicle) !== vehicle.vehicle_id ? vehicle.vehicle_id : null, vehicle.vehicle_type].filter(Boolean).join(' · ')}
              </option>)}
            </select>
            {!matches.length && <p role="status" className="mt-2 text-sm text-muted-foreground">{rows.length ? 'No matching vehicles.' : 'No vehicles have been imported.'}</p>}
          </>;
        }}
      </DataState>
    </div>
  </SectionCard>;
}

function VehicleSummary({ id, window }: { id: string; window: ExplorerWindow }) {
  const summary = useSWR(['vehicle-overview', id, window], () => explorerApi.overview(id, window));
  return <DataState data={summary.data} error={summary.error} onRetry={() => void summary.mutate()} loadingLabel="Loading vehicle summary">
    {({ vehicle, metrics, active_dates }) => <SectionCard title={vehicleName(vehicle)}
      description={`${vehicle.vehicle_id} · ${vehicle.tollguru_type ?? vehicle.vehicle_type ?? 'Class unavailable'} · ${vehicle.axle_count ? `${vehicle.axle_count} axles` : 'Axles unavailable'}`}
      action={<Link className={buttonVariants({ variant: 'outline', size: 'sm' })} href={`/vehicles/${encodeURIComponent(id)}`}>Vehicle 360°</Link>}>
      <p className="mb-2 text-sm font-medium">{active_dates} travel {active_dates === 1 ? 'date' : 'dates'}</p>
      <ExplorerTotals metrics={metrics} />
    </SectionCard>}
  </DataState>;
}

function Exploration({ mode }: { mode: Mode }) {
  const [vehicleId, setVehicleId] = useState('');
  const { filters: window } = useDateRange();
  const [page, setPage] = useState(1);
  const [trip, setTrip] = useState<string | null>(null);
  const byVehicle = mode === 'vehicle';
  const ready = byVehicle ? Boolean(vehicleId) : Boolean(window.from && window.to);
  const dates = useSWR(ready ? ['explorer-dates', vehicleId, window, page] : null, () => explorerApi.dates(window, page, vehicleId || undefined));

  return <div className="space-y-4">
    {byVehicle && <VehicleSelector value={vehicleId} onSelect={(value) => { setVehicleId(value); setPage(1); }} />}
    {(!byVehicle || vehicleId) && <DateRangeSelector optional={byVehicle} onApply={() => setPage(1)} />}
    {!!vehicleId && <VehicleSummary id={vehicleId} window={window} />}
    {ready && <section className="space-y-3" aria-label="Explorer results">
      <h2 className="font-semibold">{byVehicle ? 'Travel dates' : window.from === window.to ? 'Selected date' : 'Selected date range'}</h2>
      <DataState data={dates.data} error={dates.error} onRetry={() => void dates.mutate()} loadingLabel="Loading travel dates">
        {(rows) => <ExplorerTree rows={rows} vehicleId={vehicleId || undefined} onTrip={setTrip} onPage={setPage} />}
      </DataState>
    </section>}
    <TripDetailPanel tripId={trip} onClose={() => setTrip(null)} />
  </div>;
}

export function TollExplorerView() {
  const [mode, setMode] = useState<Mode | null>(null);
  return <div className="mx-auto max-w-6xl">
    <PageHeader title={mode ? MODES.find((option) => option.id === mode)!.label : 'Toll Explorer'}
      description={!mode ? 'How would you like to explore your toll data?' : undefined}
      actions={mode && <Button variant="outline" onClick={() => setMode(null)}><ArrowLeft aria-hidden /> Change exploration mode</Button>} />
    {!isHttpMode ? <EmptyState title="Toll Explorer requires live data" description="Open the app in live mode to explore stored trips and tolls." /> : mode ? (
      <Exploration key={mode} mode={mode} />
    ) : <div className="grid gap-4 sm:grid-cols-2">
      {MODES.map(({ id, label, detail, icon: Icon, tone }) => (
        <button key={id} type="button" onClick={() => setMode(id)} className="surface-card group flex flex-col items-start gap-5 rounded-xl border bg-card p-6 text-left transition-colors hover:border-primary/40 hover:bg-secondary/30 focus-visible:outline-2 focus-visible:outline-ring sm:p-8">
          <span className={`rounded-xl p-3 ${tone}`}><Icon aria-hidden className="size-6" /></span>
          <span className="space-y-2"><span className="block text-lg font-semibold">{label}</span><span className="block max-w-sm text-sm leading-relaxed text-muted-foreground">{detail}</span></span>
          <ArrowRight aria-hidden className="mt-auto size-5 text-primary transition-transform group-hover:translate-x-1 motion-reduce:transition-none" />
        </button>
      ))}
    </div>}
  </div>;
}
