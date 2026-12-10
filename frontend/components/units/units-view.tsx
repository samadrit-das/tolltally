'use client';

import { Truck } from 'lucide-react';
import { useMemo, useState } from 'react';
import { DataState } from '@/components/shared/data-state';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { EmptyState, KpiCard, PageHeader, SearchField, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useVehicles } from '@/hooks/use-tolltally';
import { formatCostPerKm, formatCurrency, formatDateTime, formatInteger, formatKm } from '@/lib/format';
import type { VehicleType } from '@/types';
import { VehicleDetailSheet } from './vehicle-detail-sheet';

const VEHICLE_TYPE_OPTIONS: Array<VehicleType | 'all'> = ['all', 'Box Truck', 'Dump Truck', 'Flatbed', 'Tanker', 'Tractor-Trailer'];

export function UnitsView() {
  const [search, setSearch] = useState('');
  const [vehicleType, setVehicleType] = useState<VehicleType | 'all'>('all');
  const [status, setStatus] = useState<'active' | 'inactive' | 'all'>('all');
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const vehicles = useVehicles({ search: search.trim() || undefined, vehicleType, status });
  const totals = useMemo(() => {
    const rows = vehicles.data ?? [];
    return {
      count: rows.length,
      trips: rows.reduce((sum, row) => sum + row.totalTrips, 0),
      distanceKm: rows.reduce((sum, row) => sum + row.totalDistanceKm, 0),
      tollExpense: rows.reduce((sum, row) => sum + row.tollExpense, 0),
    };
  }, [vehicles.data]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Units"
        description="Per-vehicle utilization and toll expense for the selected period. Open a unit for its trend, roads, and GPS health."
      />

      <section aria-label="Units in view" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard label="Units" value={formatInteger(totals.count)} icon={Truck} tone="blue" />
        <KpiCard label="Trips" value={formatInteger(totals.trips)} icon={Truck} tone="mint" />
        <KpiCard label="Distance" value={formatKm(totals.distanceKm)} icon={Truck} tone="lavender" />
        <KpiCard label="Toll expense" value={formatCurrency(totals.tollExpense)} icon={Truck} tone="peach" />
      </section>

      <div className="flex flex-wrap items-center gap-3">
        <SearchField label="Search units" placeholder="Search by name, plate, or VIN" value={search} onChange={setSearch} />
        <label htmlFor="unit-type" className="sr-only">
          Vehicle type
        </label>
        <select id="unit-type" value={vehicleType} onChange={(event) => setVehicleType(event.target.value as VehicleType | 'all')} className={SELECT_CLASS}>
          {VEHICLE_TYPE_OPTIONS.map((option) => (
            <option key={option} value={option}>
              {option === 'all' ? 'All types' : option}
            </option>
          ))}
        </select>
        <label htmlFor="unit-status" className="sr-only">
          Status
        </label>
        <select id="unit-status" value={status} onChange={(event) => setStatus(event.target.value as 'active' | 'inactive' | 'all')} className={SELECT_CLASS}>
          <option value="all">All statuses</option>
          <option value="active">Active</option>
          <option value="inactive">Inactive</option>
        </select>
      </div>

      <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} rows={6} loadingLabel="Loading units">
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState title="No units match these filters" description="Clear the search or change the filters." />
          ) : (
            <div className="overflow-x-auto rounded-xl border border-border bg-card surface-card">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Unit</TableHead>
                    <TableHead>Type</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Trips</TableHead>
                    <TableHead className="text-right">Distance</TableHead>
                    <TableHead className="text-right">Tolls</TableHead>
                    <TableHead className="text-right">Toll expense</TableHead>
                    <TableHead className="text-right">Cost per km</TableHead>
                    <TableHead>Last trip</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((vehicle) => (
                    <TableRow key={vehicle.id}>
                      <TableCell>
                        <Button variant="link" className="h-auto p-0 font-medium" onClick={() => setSelectedId(vehicle.id)}>
                          {vehicle.name}
                        </Button>
                      </TableCell>
                      <TableCell>
                        {vehicle.vehicleType} · {vehicle.axles}-axle
                      </TableCell>
                      <TableCell>
                        {vehicle.active ? <StatusBadge tone="mint">Active</StatusBadge> : <StatusBadge tone="yellow">Inactive</StatusBadge>}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{formatInteger(vehicle.totalTrips)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatKm(vehicle.totalDistanceKm)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatInteger(vehicle.tollCount)}</TableCell>
                      <TableCell className="text-right font-medium tabular-nums">{formatCurrency(vehicle.tollExpense)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatCostPerKm(vehicle.costPerKm)}</TableCell>
                      <TableCell className="whitespace-nowrap">{vehicle.lastTripAt ? formatDateTime(vehicle.lastTripAt) : '—'}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )
        }
      </DataState>

      <VehicleDetailSheet vehicleId={selectedId} onOpenChange={(open) => !open && setSelectedId(null)} />
    </div>
  );
}
