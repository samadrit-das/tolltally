'use client';

import { AlertTriangle, Gauge, Receipt, Route, Truck, Wallet } from 'lucide-react';
import { useState } from 'react';
import { CountBarChart } from '@/components/charts/count-bar-chart';
import { ExpenseDonut } from '@/components/charts/expense-donut';
import { HorizontalBarChart } from '@/components/charts/horizontal-bar-chart';
import { TollTrendChart } from '@/components/charts/toll-trend-chart';
import { TollActivityMap } from '@/components/maps/toll-activity-map';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, KpiCard, PageHeader, SectionCard } from '@/components/shared/ui-kit';
import { DISPLAY_SCENARIOS, scenarioValue } from '@/components/shared/toll-price-scenarios';
import { Button } from '@/components/ui/button';
import {
  useExpenseDistribution,
  useFacilityActivity,
  useFleetSummary,
  useTollFrequency,
  useTollTrends,
  useVehicleRanking,
} from '@/hooks/use-tolltally';
import { formatCurrency, formatShortDateKey } from '@/lib/format';
import { isHttpMode } from '@/services/api';
import { groupBy } from '@/services/http-analytics';
import type { TrendGranularity } from '@/types';
import { DashboardActivityGrid } from './dashboard-widgets';

const { format: formatCount } = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
});

const GRANULARITIES: Array<{ value: TrendGranularity; label: string }> = [
  { value: 'day', label: 'Daily' },
  { value: 'week', label: 'Weekly' },
  { value: 'month', label: 'Monthly' },
];

export function DashboardView() {
  const [granularity, setGranularity] = useState<TrendGranularity>('day');
  const summary = useFleetSummary();
  const trends = useTollTrends(granularity);
  const frequency = useTollFrequency();
  const expense = useExpenseDistribution();
  const ranking = useVehicleRanking();
  const facilities = useFacilityActivity();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        description="Toll spend, crossings, and fleet activity for the selected period."
      />

      <DataState data={summary.data} error={summary.error} onRetry={() => void summary.mutate()} rows={2} loadingLabel="Loading fleet metrics">
        {(fleet) => (
          <section aria-label="Key metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
            {DISPLAY_SCENARIOS.map(([field, label]) => {
              const price = fleet.pricingScenarios?.[field];
              return <KpiCard key={field} label={label} value={scenarioValue(price, true)} hint={price?.unknown_trips ? `${formatCount(price.unknown_trips)} trips with no reported price` : undefined} icon={Wallet} tone="blue" wrapValue />;
            })}
            <KpiCard label="Trips" value={formatCount(fleet.totalTrips)} hint={`${formatCount(fleet.flaggedTrips)} ${isHttpMode ? 'failed' : 'flagged'}`} icon={Route} tone="mint" />
            <KpiCard label={fleet.activeVehicles === null ? "Vehicles" : "Active vehicles"} value={fleet.activeVehicles === null ? formatCount(fleet.totalVehicles) : `${formatCount(fleet.activeVehicles)} of ${formatCount(fleet.totalVehicles)}`} icon={Truck} tone="lavender" />
            <KpiCard label="Tolls calculated" value={formatCount(fleet.totalTolls)} icon={Receipt} tone="peach" />
            {/* <KpiCard label="Average selected charge per trip" value={formatCurrency(fleet.averageTollPerTrip, fleet.currency)} icon={Gauge} tone="yellow" />
            <KpiCard label="High-cost tolls" value={formatCount(fleet.highCostTolls)} hint={isHttpMode ? "$25 USD or more" : undefined} icon={AlertTriangle} tone="pink" /> */}
          </section>
        )}
      </DataState>

      <div className="grid gap-6 xl:grid-cols-3">
        <SectionCard
          title="Selected toll charges over time"
          description="Charges use the selected payment method for each trip."
          className="xl:col-span-2"
          action={<IntervalToggle value={granularity} onChange={setGranularity} />}
        >
          <DataState data={trends.data} error={trends.error} onRetry={() => void trends.mutate()} rows={6} loadingLabel="Loading toll trend">
            {(points) => <TollTrendChart points={points} />}
          </DataState>
        </SectionCard>

        <SectionCard title="Selected toll charges by axle count" description="Share of recorded event charges by vehicle configuration.">
          <DataState data={expense.data} error={expense.error} onRetry={() => void expense.mutate()} rows={5} loadingLabel="Loading spend breakdown">
            {(slices) =>
              slices.length === 0 ? (
                <EmptyState title="No tolls in this period" />
              ) : (
                <div className="space-y-4">
                  {[...groupBy(slices, (slice) => slice.currency ?? 'USD')].map(([currency, group]) => (
                    <ExpenseDonut key={currency} slices={group} />
                  ))}
                  <ul className="space-y-2 text-sm">
                    {slices.map((slice) => (
                      <li key={`${slice.currency}-${slice.label}`} className="flex items-center justify-between gap-3">
                        <span>{slice.label}</span>
                        <span className="tabular-nums text-muted-foreground">{formatCurrency(slice.tollExpense, slice.currency)}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )
            }
          </DataState>
        </SectionCard>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <SectionCard title="Crossings per day" description="Toll crossings recorded each day.">
          <DataState data={frequency.data} error={frequency.error} onRetry={() => void frequency.mutate()} rows={6} loadingLabel="Loading crossings">
            {(points) => (
              <CountBarChart
                data={points.map((point) => ({ label: point.date, value: point.tollCount }))}
                seriesName="Crossings"
                formatLabel={formatShortDateKey}
                height={240}
              />
            )}
          </DataState>
        </SectionCard>

        <SectionCard title="Top vehicles by selected toll charges">
          <DataState data={ranking.data} error={ranking.error} onRetry={() => void ranking.mutate()} rows={6} loadingLabel="Loading vehicle ranking">
            {(rows) =>
              rows.length === 0 ? (
                <EmptyState title="No vehicle activity in this period" />
              ) : (
                <div className="space-y-4">
                  {[...groupBy(rows, (row) => row.currency ?? 'USD')].map(([currency, group]) => (
                    <HorizontalBarChart key={currency}
                      data={group.map((row) => ({ label: row.name, value: row.tollExpense }))}
                      seriesName={`Toll expense (${currency})`}
                      formatValue={(amount) => formatCurrency(amount, currency)}
                    />
                  ))}
                </div>
              )
            }
          </DataState>
        </SectionCard>
      </div>

      <SectionCard title="Toll activity by facility" description="Circle size shows how many crossings each facility recorded.">
        <DataState data={facilities.data} error={facilities.error} onRetry={() => void facilities.mutate()} rows={6} loadingLabel="Loading facility map">
          {(list) => list.length > 0 ? <TollActivityMap facilities={list} /> : <EmptyState title="No tolls with mapped locations" />}
        </DataState>
      </SectionCard>

      <DashboardActivityGrid />
    </div>
  );
}

function IntervalToggle({
  value,
  onChange,
}: {
  value: TrendGranularity;
  onChange: (value: TrendGranularity) => void;
}) {
  return (
    <div role="group" aria-label="Trend interval" className="flex gap-1 rounded-lg bg-secondary p-1">
      {GRANULARITIES.map((item) => (
        <Button
          key={item.value}
          size="sm"
          variant={value === item.value ? 'default' : 'ghost'}
          aria-pressed={value === item.value}
          onClick={() => onChange(item.value)}
        >
          {item.label}
        </Button>
      ))}
    </div>
  );
}
