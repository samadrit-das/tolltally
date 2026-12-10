'use client';

import { HorizontalBarChart } from '@/components/charts/horizontal-bar-chart';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useCostPerKm } from '@/hooks/use-tolltally';
import { formatCostPerKm, formatCurrency, formatInteger, formatKm } from '@/lib/format';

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
              <HorizontalBarChart
                data={rows.map((row) => ({ label: row.name, value: row.costPerKm }))}
                seriesName="Cost per km"
                formatValue={formatCostPerKm}
              />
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
                        <TableCell className="text-right tabular-nums">{formatCurrency(row.tollExpense)}</TableCell>
                        <TableCell className="text-right font-medium tabular-nums">{formatCostPerKm(row.costPerKm)}</TableCell>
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
