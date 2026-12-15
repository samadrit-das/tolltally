'use client';

import { ArrowUpRight, Pencil, Truck } from 'lucide-react';
import Link from 'next/link';
import { useState } from 'react';
import useSWR from 'swr';
import { Button, buttonVariants } from '@/components/ui/button';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, Pagination, StatusBadge } from '@/components/shared/ui-kit';
import { explorerApi } from '@/services/http-api';
import { matchesVehicle, vehicleName } from '@/services/explorer-models';
import { VehicleEditDrawer } from './vehicle-edit-drawer';
import { VehicleSearch } from './vehicle-search';

const PAGE_SIZE = 18;

export function LiveVehicleSettings() {
  const vehicles = useSWR('vehicle-config-list', explorerApi.vehicles);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<string | null>(null);

  return (
    <div className="space-y-5">
      <PageHeader title="Vehicle Settings" description="Manage vehicle configurations and open a vehicle’s trip history and toll costs." />
      <VehicleSearch value={search} controls="vehicle-cards" onChange={(value) => { setSearch(value); setPage(1); }} />
      <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} loadingLabel="Loading vehicles">
        {(rows) => {
          const results = rows.filter((row) => matchesVehicle(row, search));
          const pageCount = Math.ceil(results.length / PAGE_SIZE);
          const currentPage = Math.min(page, Math.max(1, pageCount));
          if (!results.length) return <EmptyState title={rows.length ? 'No matching vehicles' : 'No vehicles yet'} description={rows.length ? 'Try another ID, name, or type.' : 'Import a vehicle CSV to get started.'} />;
          return <>
            <div id="vehicle-cards" className="grid gap-4 sm:grid-cols-2 2xl:grid-cols-3">
              {results.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE).map((vehicle) => (
                <article key={vehicle.vehicle_id} className="surface-card flex min-w-0 flex-col gap-4 rounded-xl border bg-card p-5">
                  <div className="flex items-start gap-3">
                    <div className="rounded-xl bg-soft-blue p-3 text-soft-blue-foreground"><Truck aria-hidden className="size-5" /></div>
                    <div className="min-w-0 break-words"><h2 className="font-semibold">{vehicleName(vehicle)}</h2>
                      <p className="text-sm text-muted-foreground">{vehicle.vehicle_type || 'Class unavailable'}</p>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2 text-xs"><StatusBadge tone="neutral">{vehicle.axle_count ? `${vehicle.axle_count} axles` : 'Axles unavailable'}</StatusBadge>
                    {vehicleName(vehicle) !== vehicle.vehicle_id && <span className="font-mono text-muted-foreground">{vehicle.vehicle_id}</span>}
                  </div>
                  <div className="mt-auto flex flex-wrap gap-2 border-t pt-4">
                    <Button variant="outline" size="sm" onClick={() => setEditing(vehicle.vehicle_id)}><Pencil aria-hidden /> Edit<span className="sr-only"> {vehicleName(vehicle)}</span></Button>
                    <Link className={buttonVariants({ variant: 'ghost', size: 'sm' })} aria-label={`Vehicle 360° for ${vehicleName(vehicle)}`} href={`/vehicles/${encodeURIComponent(vehicle.vehicle_id)}`}><ArrowUpRight aria-hidden /> Vehicle 360°</Link>
                  </div>
                </article>
              ))}
            </div>
            {pageCount > 1 && <Pagination page={currentPage} pageCount={pageCount} total={results.length} onPageChange={setPage} />}
          </>;
        }}
      </DataState>
      {editing && <VehicleEditDrawer key={editing} vehicleId={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
