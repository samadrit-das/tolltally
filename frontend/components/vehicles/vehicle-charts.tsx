'use client';

import { useState } from 'react';
import useSWR from 'swr';
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, Pagination, SectionCard } from '@/components/shared/ui-kit';
import { formatCurrency, formatShortDateKey } from '@/lib/format';
import { knownTripCosts, type ExplorerDate, type ExplorerWindow } from '@/services/explorer-models';
import { explorerApi } from '@/services/http-api';

const COLORS = ['#5276bd', '#368377', '#8562a8', '#b06d37'];

function CostChart({ rows, currencies }: { rows: Array<{ label: string; costs: Record<string, number | null> }>; currencies: string[] }) {
  if (!currencies.length) return <EmptyState title="No currency-denominated costs in this period" />;
  return <div className="space-y-4">
    {currencies.map((currency, index) => (
      <div key={currency} className="h-44 min-w-0">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} accessibilityLayer>
            <CartesianGrid vertical={false} stroke="var(--border)" />
            <XAxis dataKey="label" tickLine={false} minTickGap={15} fontSize={11} />
            <YAxis width={62} tickLine={false} fontSize={11} />
            <Tooltip formatter={(value) => formatCurrency(Number(value), currency)} />
            <Legend />
            <Bar dataKey={`costs.${currency}`} name={currency} fill={COLORS[index % COLORS.length]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    ))}
  </div>;
}

export function VehicleDailyCharts({ dates }: { dates: ExplorerDate[] }) {
  const ordered = [...dates].reverse();
  const currencies = [...new Set(ordered.flatMap(({ metrics }) => metrics.totals_by_currency.flatMap((row) => row.currency ?? [])))].sort();
  const rows = ordered.map(({ date, metrics }) => ({
    label: formatShortDateKey(date), date, trips: metrics.trip_count, distance: metrics.distance_km,
    costs: Object.fromEntries(currencies.map((currency) => [currency, metrics.totals_by_currency.find((row) => row.currency === currency)?.cost
      ?? (metrics.currency_neutral_zero_trips === metrics.trip_count ? 0 : null)])),
  }));
  return <div className="grid gap-4 xl:grid-cols-2">
    <SectionCard title="Toll expenditure by date" description="Known prices for the visible travel dates.">
      <CostChart rows={rows} currencies={currencies} />
    </SectionCard>
    <SectionCard title="Trips and distance by date" description="Daily total trips and kilometers for the visible travel dates.">
      <div className="h-52 min-w-0">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} accessibilityLayer>
            <CartesianGrid vertical={false} stroke="var(--border)" />
            <XAxis dataKey="label" tickLine={false} minTickGap={15} fontSize={11} />
            <YAxis yAxisId="trips" allowDecimals={false} width={32} fontSize={11} />
            <YAxis yAxisId="distance" orientation="right" width={48} fontSize={11} unit=" km" />
            <Tooltip labelFormatter={(_, points) => points?.[0]?.payload.date ?? ''} />
            <Legend />
            <Line yAxisId="trips" dataKey="trips" name="Trips" stroke={COLORS[0]} strokeWidth={2} isAnimationActive={false} />
            <Line yAxisId="distance" dataKey="distance" name="Distance (km)" stroke={COLORS[1]} strokeWidth={2} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </SectionCard>
  </div>;
}

export function VehicleTripCostChart({ vehicleId, window }: { vehicleId: string; window: ExplorerWindow }) {
  const [page, setPage] = useState(1);
  const trips = useSWR(['vehicle-trip-cost', vehicleId, window, page], () => explorerApi.trips(vehicleId, window, page, 'desc'));
  return <SectionCard title="Toll cost per trip" description="Trips are ordered by UTC start time. Unpriced trips leave a gap.">
    <DataState data={trips.data} error={trips.error} onRetry={() => void trips.mutate()} loadingLabel="Loading trip prices">
      {(results) => {
        const currencies = [...new Set(results.items.flatMap((trip) => knownTripCosts(trip).flatMap((row) => row.currency ?? [])))].sort();
        const rows = results.items.map((trip, index) => ({
          label: `Trip ${(page - 1) * results.pageSize + index + 1}`,
          costs: Object.fromEntries(currencies.map((currency) => [currency, knownTripCosts(trip).find((row) => row.currency === currency)?.cost
            ?? (trip.status === 'completed' && trip.tollCount === 0 ? 0 : null)])),
        }));
        return <>
          {rows.length ? <CostChart rows={rows} currencies={currencies} /> : <EmptyState title="No trips in this period" />}
          {results.pageCount > 1 && <Pagination page={page} pageCount={results.pageCount} total={results.total} onPageChange={setPage} />}
        </>;
      }}
    </DataState>
  </SectionCard>;
}
