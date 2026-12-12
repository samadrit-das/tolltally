'use client';

import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useGpsHealth } from '@/hooks/use-tolltally';
import { formatInteger } from '@/lib/format';
import type { Severity } from '@/types';

const SEVERITY_TONE: Record<Severity, Tone> = {
  none: 'mint',
  low: 'yellow',
  medium: 'peach',
  high: 'pink',
};

export function GpsHealthTab() {
  const health = useGpsHealth();

  return (
    <SectionCard
      title="GPS health by unit"
      description="Gaps and invalid points affect trip completeness and can understate toll expense. Review warnings before finalizing totals."
    >
      <DataState data={health.data} error={health.error} onRetry={() => void health.mutate()} rows={6} loadingLabel="Loading GPS health">
        {(reports) =>
          reports.length === 0 ? (
            <EmptyState title="No GPS data available" description="Import GPS files to see signal quality by unit." />
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Unit</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Issue</TableHead>
                    <TableHead className="text-right">Gaps</TableHead>
                    <TableHead className="text-right">Longest gap</TableHead>
                    <TableHead className="text-right">Invalid / duplicate</TableHead>
                    <TableHead className="text-right">Affected trips</TableHead>
                    <TableHead>Explanation</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {reports.map((report) => (
                    <TableRow key={report.vehicleId}>
                      <TableCell className="font-medium">{report.vehicleName}</TableCell>
                      <TableCell>
                        <StatusBadge tone={report.status === 'healthy' ? 'mint' : report.status === 'unknown' ? 'blue' : SEVERITY_TONE[report.severity]}>
                          {report.status === 'healthy' ? 'Healthy' : report.status === 'unknown' ? 'Unknown' : 'Warning'}
                        </StatusBadge>
                      </TableCell>
                      <TableCell>{report.status === 'unknown' ? '—' : report.issueType}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatInteger(report.status === 'unknown' ? null : report.gapCount)}</TableCell>
                      <TableCell className="text-right tabular-nums">{report.status === 'unknown' ? '—' : `${report.maxGapMinutes} min`}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {report.status === 'unknown' ? '—' : `${formatInteger(report.invalidPoints)} / ${formatInteger(report.duplicatePoints)}`}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{formatInteger(report.affectedTripIds.length)}</TableCell>
                      <TableCell className="max-w-80 whitespace-normal text-muted-foreground">{report.explanation}</TableCell>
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
