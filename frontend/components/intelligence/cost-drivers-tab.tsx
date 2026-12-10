'use client';

import { CountBarChart } from '@/components/charts/count-bar-chart';
import { HorizontalBarChart } from '@/components/charts/horizontal-bar-chart';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useExpensiveRoads, useHourlyCosts } from '@/hooks/use-tolltally';
import { formatCurrency, formatDecimal, formatInteger, formatPercent } from '@/lib/format';

export function CostDriversTab() {
  const roads = useExpensiveRoads();
  const hourly = useHourlyCosts();

  return (
    <div className="grid gap-6 xl:grid-cols-2">
      <SectionCard title="Costliest roads" description="Total toll spend by road, with each road's share of the period.">
        <DataState data={roads.data} error={roads.error} onRetry={() => void roads.mutate()} rows={6} loadingLabel="Loading roads">
          {(rows) =>
            rows.length === 0 ? (
              <EmptyState title="No road costs in this period" />
            ) : (
              <div className="space-y-6">
                <HorizontalBarChart
                  data={rows.slice(0, 8).map((row) => ({ label: row.road, value: row.totalCost }))}
                  seriesName="Toll cost"
                  formatValue={formatCurrency}
                />
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Road</TableHead>
                        <TableHead className="text-right">Crossings</TableHead>
                        <TableHead className="text-right">Average</TableHead>
                        <TableHead className="text-right">Share</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {rows.map((row) => (
                        <TableRow key={row.road}>
                          <TableCell className="font-medium">{row.road}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatInteger(row.crossings)}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatCurrency(row.averageCost)}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatPercent(row.shareOfSpend)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            )
          }
        </DataState>
      </SectionCard>

      <SectionCard title="Crossings by hour" description="When toll crossings happen across the day (UTC).">
        <DataState data={hourly.data} error={hourly.error} onRetry={() => void hourly.mutate()} rows={6} loadingLabel="Loading hourly pattern">
          {(hours) => (
            <CountBarChart
              data={hours.map((hour) => ({ label: `${String(hour.hour).padStart(2, '0')}:00`, value: hour.tollCount }))}
              seriesName="Crossings"
              height={280}
            />
          )}
        </DataState>
        <p className="mt-4 text-sm text-muted-foreground">
          Average hourly spend is {formatCurrency(averageHourlyCost(hourly.data ?? []))}. Use this to spot peak-rate windows.
        </p>
      </SectionCard>
    </div>
  );
}

function averageHourlyCost(hours: Array<{ totalCost: number }>): number {
  if (hours.length === 0) return 0;
  return Number(formatDecimal(hours.reduce((sum, hour) => sum + hour.totalCost, 0) / hours.length).replace(/,/g, ''));
}
