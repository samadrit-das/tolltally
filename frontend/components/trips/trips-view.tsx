'use client';

import Link from 'next/link';
import { Download, Flag, Gauge, Route, Wallet } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { DataState } from '@/components/shared/data-state';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { EmptyState, KpiCard, PageHeader, Pagination, SearchField, SortableHead, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useDateRange } from '@/hooks/use-date-range';
import { useFleetSummary, useTrips, useVehicleConfig } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { formatCurrency, formatDateTime, formatDuration, formatInteger, formatKm } from '@/lib/format';
import { api, isHttpMode } from '@/services/api';
import type { GpsQuality, SortDirection, TripSortKey, TripStatus } from '@/types';
import { TripBookmarkButton } from './trip-bookmark-button';

const STATUS_OPTIONS: Array<{ value: TripStatus | 'all'; label: string }> = [
  { value: 'all', label: 'All statuses' },
  { value: 'completed', label: 'Completed' },
  isHttpMode ? { value: 'detected', label: 'Detected' } : { value: 'flagged', label: 'Flagged' },
  { value: 'processing_failed', label: 'Processing failed' },
];

const STATUS_TONE: Record<TripStatus, Tone> = {
  completed: 'mint',
  detected: 'blue',
  flagged: 'pink',
  processing_failed: 'peach',
};

const QUALITY_TONE: Record<GpsQuality, Tone> = {
  good: 'mint',
  unknown: 'blue',
  fair: 'yellow',
  poor: 'pink',
};

const PAGE_SIZE = 12;
const VIEWS = [
  { value: 'charged', label: 'Charged trips' },
  { value: 'all', label: 'All trips' },
  { value: 'bookmarked', label: 'Bookmarked' },
] as const;

export function TripsView() {
  const { filters } = useDateRange();
  const [vehicleId, setVehicleId] = useState('all');
  const [status, setStatus] = useState<TripStatus | 'all'>('all');
  const [view, setView] = useState<typeof VIEWS[number]['value']>('charged');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [sortBy, setSortBy] = useState<TripSortKey>('startTime');
  const [sortDir, setSortDir] = useState<SortDirection>('desc');
  const [exporting, setExporting] = useState(false);

  useEffect(() => setPage(1), [filters.from, filters.to]);

  const scope = {
    vehicleId: vehicleId === 'all' ? undefined : vehicleId,
    status: view === 'charged' ? undefined : status,
    search: search.trim() || undefined,
    charged: view === 'charged' || undefined,
    bookmarked: view === 'bookmarked' || undefined,
  };

  const trips = useTrips({ ...scope, page, pageSize: PAGE_SIZE, sortBy, sortDir });
  const summary = useFleetSummary();
  const pageCount = trips.data?.pageCount;
  useEffect(() => {
    if (!trips.isLoading && pageCount !== undefined && page > Math.max(1, pageCount)) setPage(Math.max(1, pageCount));
  }, [page, pageCount, trips.isLoading]);
  const vehicles = useVehicleConfig();
  const vehicleNames = useMemo(
    () => new Map((vehicles.data ?? []).map((vehicle) => [vehicle.id, vehicle.name])),
    [vehicles.data],
  );

  function changeFilter<T>(setter: (value: T) => void) {
    return (value: T) => {
      setter(value);
      setPage(1);
    };
  }

  function toggleSort(key: TripSortKey) {
    if (key === sortBy) {
      setSortDir((current) => (current === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortBy(key);
      setSortDir('desc');
    }
    setPage(1);
  }

  async function exportCsv() {
    setExporting(true);
    try {
      const blob = await api.exportTrips({ ...filters, ...scope });
      downloadBlob(blob, 'trips.csv');
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not export trips.'));
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Trips"
        description="Totals cover the selected date range. Use the table filters to find specific trips."
        actions={
          <Button variant="outline" onClick={() => void exportCsv()} disabled={exporting}>
            <Download aria-hidden />
            {isHttpMode ? 'Export completed CSV' : 'Export CSV'}
          </Button>
        }
      />

      <div role="group" aria-label="Trip views" className="inline-flex max-w-full flex-wrap rounded-lg bg-secondary p-1">
        {VIEWS.map(({ value, label }) => <Button key={value} type="button" size="sm" variant="ghost" aria-pressed={view === value}
          className="aria-pressed:bg-card aria-pressed:shadow-sm" onClick={() => changeFilter(setView)(value)}>{label}</Button>)}
      </div>

      <DataState data={summary.isLoading ? undefined : summary.data} error={summary.error} onRetry={() => void summary.mutate()} rows={2} loadingLabel="Loading trip summary">
        {(stats) => (
          <section aria-label="Trip summary" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Trips" value={formatInteger(stats.totalTrips)} icon={Route} tone="blue" />
            <KpiCard label="Distance" value={formatKm(stats.totalDistanceKm)} icon={Gauge} tone="mint" />
            <KpiCard label="Toll spend" value={formatCurrency(stats.totalTollExpense, stats.currency, stats.costs)} icon={Wallet} tone="lavender" wrapValue />
            <KpiCard label={isHttpMode ? "Failed" : "Flagged"} value={formatInteger(stats.flaggedTrips)} hint="Needs review" icon={Flag} tone="pink" />
          </section>
        )}
      </DataState>

      <div className="flex flex-wrap items-center gap-3">
        <SearchField label="Search trips" placeholder={isHttpMode ? "Search trip or vehicle ID" : "Search origin or destination"} value={search} onChange={changeFilter(setSearch)} />
        <label htmlFor="trip-vehicle" className="sr-only">
          Vehicle
        </label>
        <select id="trip-vehicle" value={vehicleId} onChange={(event) => changeFilter(setVehicleId)(event.target.value)} className={SELECT_CLASS}>
          <option value="all">All vehicles</option>
          {(vehicles.data ?? []).map((vehicle) => (
            <option key={vehicle.id} value={vehicle.id}>
              {vehicle.name}
            </option>
          ))}
        </select>
        {view !== 'charged' && <><label htmlFor="trip-status" className="sr-only">
          Status
        </label>
        <select
          id="trip-status"
          value={status}
          onChange={(event) => changeFilter(setStatus)(event.target.value as TripStatus | 'all')}
          className={SELECT_CLASS}
        >
          {STATUS_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select></>}
      </div>

      <DataState data={trips.isLoading ? undefined : trips.data} error={trips.error} onRetry={() => void trips.mutate()} rows={8} loadingLabel="Loading trips">
        {(result) =>
          result.items.length === 0 ? (
            <>
              <EmptyState title={view === 'charged' ? 'No charged trips match your filters' : view === 'bookmarked' ? 'No bookmarked trips match your filters' : 'No trips match your filters'} />
              {result.page > 1 && <Pagination page={result.page} pageCount={result.pageCount} total={result.total} onPageChange={setPage} />}
            </>
          ) : (
            <>
              <div className="overflow-x-auto rounded-xl border border-border bg-card surface-card">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-12"><span className="sr-only">Bookmark</span></TableHead>
                      <SortableHead label="Started" active={sortBy === 'startTime'} direction={sortDir} onSort={() => toggleSort('startTime')} />
                      <TableHead>Vehicle</TableHead>
                      <TableHead>Route</TableHead>
                      <SortableHead label="Distance" active={sortBy === 'distanceKm'} direction={sortDir} onSort={() => toggleSort('distanceKm')} />
                      <SortableHead label="Duration" active={sortBy === 'durationMinutes'} direction={sortDir} onSort={() => toggleSort('durationMinutes')} />
                      <TableHead className="text-right">Tolls</TableHead>
                      <SortableHead label="Cost" active={sortBy === 'tollCost'} direction={sortDir} onSort={() => toggleSort('tollCost')} className="text-right" />
                      <TableHead className="text-right">Min toll</TableHead>
                      <TableHead className="text-right">Max toll</TableHead>
                      <TableHead>GPS</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {result.items.map((trip) => (
                      <TableRow key={trip.id}>
                        <TableCell><TripBookmarkButton tripId={trip.id} bookmarked={trip.bookmarked} compact /></TableCell>
                        <TableCell className="whitespace-nowrap">
                          <Link href={`/trips/${encodeURIComponent(trip.id)}`} className="font-medium text-link underline-offset-4 hover:underline">
                            {formatDateTime(trip.startTime)}
                          </Link>
                        </TableCell>
                        <TableCell title={trip.vehicleId}>{vehicleNames.get(trip.vehicleId) ?? `Truck ending ${trip.vehicleId.slice(-4)}`}</TableCell>
                        <TableCell className="min-w-44 whitespace-normal">
                          {trip.originName} → {trip.destinationName}
                        </TableCell>
                        <TableCell className="whitespace-nowrap">{formatKm(trip.distanceKm)}</TableCell>
                        <TableCell className="whitespace-nowrap">{formatDuration(trip.durationMinutes)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatInteger(trip.tollCount)}</TableCell>
                        <TableCell className="text-right font-medium tabular-nums">{formatCurrency(trip.tollCost ?? trip.costs?.[0]?.cost ?? null, trip.currency ?? trip.costs?.[0]?.currency ?? null, trip.costs)}</TableCell>
                        <TableCell className="whitespace-nowrap text-right tabular-nums">{trip.tollChargeRanges?.map(({ min, currency }) => formatCurrency(min, currency)).join(' · ') || formatCurrency(null)}</TableCell>
                        <TableCell className="whitespace-nowrap text-right tabular-nums">{trip.tollChargeRanges?.map(({ max, currency }) => formatCurrency(max, currency)).join(' · ') || formatCurrency(null)}</TableCell>
                        <TableCell>
                          <StatusBadge tone={QUALITY_TONE[trip.gpsQuality]}>
                            {trip.gpsQuality.charAt(0).toUpperCase() + trip.gpsQuality.slice(1)}
                          </StatusBadge>
                        </TableCell>
                        <TableCell>
                          <StatusBadge tone={STATUS_TONE[trip.status]}>{STATUS_OPTIONS.find((o) => o.value === trip.status)?.label}</StatusBadge>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <Pagination page={result.page} pageCount={result.pageCount} total={result.total} onPageChange={setPage} />
            </>
          )
        }
      </DataState>
    </div>
  );
}
