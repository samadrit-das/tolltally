'use client';

import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useSavingsOpportunities } from '@/hooks/use-tolltally';
import { formatCurrency, formatInteger } from '@/lib/format';
import type { RouteConfidence } from '@/types';

const CONFIDENCE_TONE: Record<RouteConfidence, Tone> = {
  strong: 'mint',
  limited: 'yellow',
  insufficient: 'pink',
};

const CONFIDENCE_LABEL: Record<RouteConfidence, string> = {
  strong: 'Strong',
  limited: 'Limited',
  insufficient: 'Insufficient',
};

export function RouteOpportunitiesTab() {
  const opportunities = useSavingsOpportunities();

  return (
    <SectionCard
      title="Estimated route opportunities"
      description="Recurring routes where toll cost varied between trips. The potential difference is an estimate based on observed trips, not a guaranteed saving."
    >
      <DataState data={opportunities.data} error={opportunities.error} onRetry={() => void opportunities.mutate()} rows={6} loadingLabel="Loading opportunities">
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState title="No recurring routes found" description="Opportunities appear once the same route is driven several times." />
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Route</TableHead>
                    <TableHead>Axles</TableHead>
                    <TableHead className="text-right">Trips</TableHead>
                    <TableHead className="text-right">Cost range</TableHead>
                    <TableHead className="text-right">Potential difference</TableHead>
                    <TableHead>Confidence</TableHead>
                    <TableHead className="max-w-80">Insight</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow key={row.routeKey}>
                      <TableCell className="font-medium">
                        {row.originName} → {row.destinationName}
                      </TableCell>
                      <TableCell>{row.axles}-axle</TableCell>
                      <TableCell className="text-right tabular-nums">{formatInteger(row.tripCount)}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatCurrency(row.minCost)} – {formatCurrency(row.maxCost)}
                      </TableCell>
                      <TableCell className="text-right font-medium tabular-nums">{formatCurrency(row.potentialDifference)}</TableCell>
                      <TableCell>
                        <StatusBadge tone={CONFIDENCE_TONE[row.confidence]}>{CONFIDENCE_LABEL[row.confidence]}</StatusBadge>
                      </TableCell>
                      <TableCell className="max-w-80 whitespace-normal text-muted-foreground">{row.insight}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )
        }
      </DataState>
    </SectionCard>
  );
}
