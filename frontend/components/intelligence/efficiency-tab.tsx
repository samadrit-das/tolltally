'use client';

import { HorizontalBarChart } from '@/components/charts/horizontal-bar-chart';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useCostPerKm } from '@/hooks/use-tolltally';
import { formatCostPerKm, formatCurrency, formatInteger, formatKm } from '@/lib/format';

import { groupBy } from '@/services/http-analytics';

export function EfficiencyTab() {
  const efficiency = useCostPerKm();

  return (
    <SectionCard title="Toll cost per km" description="Toll expense divided by distance driven. Compare like-for-like vehicle configurations.">
      <DataState data={efficiency.data} error={efficiency.error} onRetry={() => void efficiency.mutate()} rows={6} loadingLabel="Loading cost per km">
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState title="No distance data in this period" />
          ) : (
            <div className="space-y-6">
              {[...groupBy(rows, (row) => row.currency ?? 'USD')].map(([currency, group]) => {
                const data = group.flatMap((row) => row.costPerKm === null ? [] : [{ label: row.name, value: row.costPerKm }]);
                return data.length > 0 && <HorizontalBarChart key={currency}
                  data={data} seriesName={`Cost per km (${currency})`}
                  formatValue={(amount) => formatCostPerKm(amount, currency)}
                />;
              })}
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Unit</TableHead>
                      <TableHead className="text-right">Trips</TableHead>
                      <TableHead className="text-right">Distance</TableHead>
                      <TableHead className="text-right">Toll expense</TableHead>
                      <TableHead className="text-right">Cost per km</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((row) => (
                      <TableRow key={row.vehicleId}>
                        <TableCell className="font-medium">{row.name}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatInteger(row.trips)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatKm(row.distanceKm)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatCurrency(row.tollExpense, row.currency, row.costs)}</TableCell>
                        <TableCell className="text-right font-medium tabular-nums">{formatCostPerKm(row.costPerKm, row.currency)}</TableCell>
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
  );
}
