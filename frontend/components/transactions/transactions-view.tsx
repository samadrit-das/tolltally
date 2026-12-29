'use client';

import { AlertTriangle, Download, Gauge, Receipt, Route, Wallet } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { DataState } from '@/components/shared/data-state';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { EmptyState, KpiCard, PageHeader, Pagination, SearchField, SortableHead, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useDateRange } from '@/hooks/use-date-range';
import { useFleetSummary, useToll, useTolls, useTollSummary, useVehicleConfig } from '@/hooks/use-tolltally';
import { downloadBlob } from '@/lib/download';
import { getErrorMessage } from '@/lib/errors';
import { formatCurrency, formatInteger } from '@/lib/format';
import { formatTollTransactionTime } from '@/lib/toll-time';
import { api, isHttpMode } from '@/services/api';
import type { SortDirection, TollFilters, TollSortKey, TollType } from '@/types';
import { TransactionDetailSheet } from './transaction-detail-sheet';

type TransactionView = 'all' | 'gps' | 'transponder' | 'uncertain' | 'barrier' | 'ticket';

const VIEW_LABELS: Record<TransactionView, string> = {
  all: 'All',
  gps: 'GPS',
  transponder: 'Transponder',
  uncertain: 'Uncertain',
  barrier: 'Barrier',
  ticket: 'Ticket',
};

const VIEW_FILTERS: Record<TransactionView, Pick<TollFilters, 'detection' | 'status' | 'tollType'>> = {
  all: {},
  gps: { detection: 'GPS' },
  transponder: { detection: 'Transponder' },
  uncertain: { status: 'uncertain' },
  barrier: { tollType: 'barrier' },
  ticket: { tollType: 'ticket' },
};

export const TOLL_TYPE_LABEL: Record<TollType, string> = {
  barrier: 'Barrier',
  ticket: 'Ticket',
  open_road: 'Open road',
  unknown: 'Unknown',
};

const PAGE_SIZE = 12;

export function TransactionsView() {
  const { filters } = useDateRange();
  const [view, setView] = useState<TransactionView>('all');
  const [vehicleId, setVehicleId] = useState('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [sortBy, setSortBy] = useState<TollSortKey>('timestamp');
  const [sortDir, setSortDir] = useState<SortDirection>('desc');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  useEffect(() => setPage(1), [filters.from, filters.to]);

  const scope = {
    ...VIEW_FILTERS[view],
    vehicleId: vehicleId === 'all' ? undefined : vehicleId,
    search: search.trim() || undefined,
  };

  const tolls = useTolls({ ...scope, page, pageSize: PAGE_SIZE, sortBy, sortDir });
  const summary = useTollSummary(scope.vehicleId);
  const fleet = useFleetSummary();
  const vehicles = useVehicleConfig();
  const vehicleNames = useMemo(
    () => new Map((vehicles.data ?? []).map((vehicle) => [vehicle.id, vehicle.name])),
    [vehicles.data],
  );

  function changeView(next: TransactionView) {
    setView(next);
    setPage(1);
  }

  function changeVehicle(next: string) {
    setVehicleId(next);
    setPage(1);
  }

  function changeSearch(next: string) {
    setSearch(next);
    setPage(1);
  }

  function toggleSort(key: TollSortKey) {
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
      const blob = await api.exportTolls({ ...filters, ...(isHttpMode ? { vehicleId: scope.vehicleId } : scope) });
      downloadBlob(blob, 'tolls.csv');
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not export transactions.'));
    } finally {
      setExporting(false);
    }
  }

  const detail = useToll(selectedId);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Transactions"
        description="Toll spend and trip count cover the selected date range. Open a transaction to see its charge and related trip."
        actions={
          <Button variant="outline" onClick={() => void exportCsv()} disabled={exporting}>
            <Download aria-hidden />
            Export CSV
          </Button>
        }
      />

      <section aria-label="Toll summary" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <DataState data={fleet.data} error={fleet.error} onRetry={() => void fleet.mutate()} rows={1} loadingLabel="Loading fleet metrics">
          {(stats) => <>
            <KpiCard label="Toll spend" value={formatCurrency(stats.totalTollExpense, stats.currency, stats.costs)} icon={Wallet} tone="blue" wrapValue />
            <KpiCard label="Trips" value={formatInteger(stats.totalTrips)} icon={Route} tone="blue" />
          </>}
        </DataState>
        <DataState data={summary.data} error={summary.error} onRetry={() => void summary.mutate()} rows={1} loadingLabel="Loading transaction metrics">
          {(stats) => <>
            <KpiCard label="Transactions" value={formatInteger(stats.totalTolls)} hint={isHttpMode ? undefined : `${formatInteger(stats.gpsTolls)} GPS-detected`} icon={Receipt} tone="mint" />
            <KpiCard label="Average toll" value={formatCurrency(stats.averageToll, stats.currency)} hint={`Highest ${formatCurrency(stats.highestToll, stats.currency)}`} icon={Gauge} tone="lavender" />
            {!isHttpMode && <KpiCard label="Uncertain" value={formatInteger(stats.uncertainTolls)} hint="Needs review" icon={AlertTriangle} tone="peach" />}
          </>}
        </DataState>
      </section>

      <div className="flex flex-col gap-4">
        <Tabs value={view} onValueChange={(value) => changeView(value as TransactionView)}>
          <TabsList className="h-auto flex-wrap">
            {(isHttpMode ? ['all', 'barrier', 'ticket'] as const : Object.keys(VIEW_LABELS) as TransactionView[]).map((key) => (
              <TabsTrigger key={key} value={key}>
                {VIEW_LABELS[key]}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="flex flex-wrap items-center gap-3">
          <SearchField
            label="Search transactions"
            placeholder="Search facility or road"
            value={search}
            onChange={changeSearch}
          />
          <label htmlFor="transaction-vehicle" className="sr-only">
            Vehicle
          </label>
          <select
            id="transaction-vehicle"
            value={vehicleId}
            onChange={(event) => changeVehicle(event.target.value)}
            className={SELECT_CLASS}
          >
            <option value="all">All vehicles</option>
            {(vehicles.data ?? []).map((vehicle) => (
              <option key={vehicle.id} value={vehicle.id}>
                {vehicle.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      <DataState data={tolls.data} error={tolls.error} onRetry={() => void tolls.mutate()} rows={8} loadingLabel="Loading transactions">
        {(result) =>
          result.items.length === 0 ? (
            <>
              <EmptyState title="No transactions on this page" description="Try another period, vehicle, or view." />
              {result.page > 1 && <Pagination page={result.page} pageCount={result.pageCount} total={result.total} onPageChange={setPage} />}
            </>
          ) : (
            <>
              <div className="overflow-x-auto rounded-xl border border-border bg-card surface-card">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Facility</TableHead>
                      <TableHead>Road</TableHead>
                      <TableHead>Vehicle</TableHead>
                      <SortableHead label="Local toll time" active={sortBy === 'timestamp'} direction={sortDir} onSort={() => toggleSort('timestamp')} />
                      {!isHttpMode && <TableHead>Detection</TableHead>}
                      <TableHead>Type</TableHead>
                      <TableHead>Status</TableHead>
                      <SortableHead
                        label="Amount"
                        active={sortBy === 'calculatedToll'}
                        direction={sortDir}
                        onSort={() => toggleSort('calculatedToll')}
                        className="text-right"
                      />
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {result.items.map((toll) => (
                      <TableRow key={toll.id}>
                        <TableCell>
                          <Button variant="link" className="h-auto p-0" onClick={() => setSelectedId(toll.id)}>
                            {toll.facilityName}
                          </Button>
                        </TableCell>
                        <TableCell>{toll.road}</TableCell>
                        <TableCell>{vehicleNames.get(toll.vehicleId) ?? toll.vehicleId}</TableCell>
                        <TableCell className="whitespace-nowrap">{formatTollTransactionTime(toll)}</TableCell>
                        {!isHttpMode && <TableCell>{toll.detection ?? '—'}</TableCell>}
                        <TableCell>{TOLL_TYPE_LABEL[toll.tollType]}</TableCell>
                        <TableCell>
                          {toll.status === 'uncertain' ? (
                            <StatusBadge tone="peach">Uncertain</StatusBadge>
                          ) : (
                            <StatusBadge tone="mint">Calculated</StatusBadge>
                          )}
                        </TableCell>
                        <TableCell className="text-right font-medium tabular-nums">{formatCurrency(toll.calculatedToll, toll.currency)}</TableCell>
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

      <TransactionDetailSheet
        open={selectedId !== null}
        toll={detail.data}
        error={detail.error}
        onRetry={() => void detail.mutate()}
        vehicleName={detail.data ? vehicleNames.get(detail.data.vehicleId) : undefined}
        onOpenChange={(open) => {
          if (!open) setSelectedId(null);
        }}
      />
    </div>
  );
}
