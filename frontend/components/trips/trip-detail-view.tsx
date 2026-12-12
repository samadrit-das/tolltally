'use client';

import { AlertTriangle, Receipt, Route, Signal } from 'lucide-react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useState } from 'react';
import { toast } from 'sonner';
import { DataState } from '@/components/shared/data-state';
import { KpiCard, PageHeader, SectionCard, StatusBadge, EmptyState, type Tone } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { refreshAllData, useTrip } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { formatCurrency, formatDateTime, formatDuration, formatInteger, formatKm, formatTime } from '@/lib/format';
import { api, isHttpMode } from '@/services/api';
import type { GpsQuality, TripStatus } from '@/types';

const TripRouteMap = dynamic(() => import('@/components/maps/trip-route-map').then((module) => module.TripRouteMap), {
  ssr: false,
  loading: () => <div className="h-80 w-full animate-pulse rounded-lg bg-muted" aria-hidden />,
});

const STATUS_LABEL: Record<TripStatus, string> = {
  completed: 'Completed',
  detected: 'Detected',
  flagged: 'Flagged',
  processing_failed: 'Processing failed',
};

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

export function TripDetailView({ tripId }: { tripId: string }) {
  const trip = useTrip(tripId);
  const [resolving, setResolving] = useState(false);

  async function resolveFlag() {
    setResolving(true);
    try {
      await api.resolveFlaggedTrip(tripId);
      await refreshAllData();
      toast.success('Flag resolved. Totals now include this trip.');
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not resolve this flag.'));
    } finally {
      setResolving(false);
    }
  }

  return (
    <DataState data={trip.data} error={trip.error} onRetry={() => void trip.mutate()} rows={8} loadingLabel="Loading trip">
      {(details) => (
        <div className="space-y-6">
          <PageHeader
            title={`${details.originName} → ${details.destinationName}`}
            description={`${formatDateTime(details.startTime)} to ${formatTime(details.endTime)} · ${formatDuration(details.durationMinutes)} · ${formatKm(details.distanceKm)}`}
            actions={
              <>
                <Button variant="outline" nativeButton={false} render={<Link href="/trips" />}>
                  Back to trips
                </Button>
                {!isHttpMode && details.status === 'flagged' ? (
                  <Button onClick={() => void resolveFlag()} disabled={resolving}>
                    Mark flag resolved
                  </Button>
                ) : null}
              </>
            }
          />

          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge tone={STATUS_TONE[details.status]}>{STATUS_LABEL[details.status]}</StatusBadge>
            <StatusBadge tone={QUALITY_TONE[details.gpsQuality]}>GPS {details.gpsQuality}</StatusBadge>
          </div>

          {details.flagReason ? (
            <div role="alert" className="rounded-lg bg-soft-pink p-4 text-sm text-soft-pink-foreground">
              {details.flagReason}
            </div>
          ) : null}

          <section aria-label="Trip metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Toll cost" value={formatCurrency(details.tollCost, details.currency, details.costs)} icon={Receipt} tone="blue" />
            <KpiCard label="Toll crossings" value={formatInteger(details.tollCount)} icon={Route} tone="mint" />
            <KpiCard label="GPS gaps" value={formatInteger(details.gpsQuality === 'unknown' ? null : details.gapCount)} hint={details.gapCount ? `Longest ${details.maxGapMinutes} min` : undefined} icon={Signal} tone="peach" />
            <KpiCard label="Invalid points" value={formatInteger(details.gpsQuality === 'unknown' ? null : details.invalidPoints + details.duplicatePoints)} hint={details.gpsQuality === 'unknown' ? undefined : `${details.duplicatePoints} duplicate`} icon={AlertTriangle} tone="pink" />
          </section>

          <SectionCard title="Route" description="Solid line: recorded GPS. Dashed red: gaps in signal. Orange markers: toll plazas.">
            {details.route.length ? <TripRouteMap route={details.route} gaps={details.gaps} tolls={details.tolls} /> : <EmptyState title="No route geometry available" />}
          </SectionCard>

          <div className="grid gap-6 xl:grid-cols-2">
            <SectionCard title="Toll crossings" description="Calculated tolls on this trip.">
              {details.tolls.length === 0 ? (
                <EmptyState title={details.status === 'detected' ? "Tolls are pending" : details.status === 'processing_failed' ? "Toll processing failed" : "No tolls on this trip"} />
              ) : (
                <ul className="divide-y divide-border">
                  {details.tolls.map((toll) => (
                    <li key={toll.id} className="flex items-center justify-between gap-3 py-3 text-sm">
                      <div className="min-w-0">
                        <p className="truncate font-medium">{toll.facilityName}</p>
                        <p className="text-xs text-muted-foreground">
                          {toll.entryName} → {toll.exitName} · {formatTime(toll.timestamp)}
                        </p>
                      </div>
                      <span className="shrink-0 tabular-nums font-medium">{formatCurrency(toll.calculatedToll, toll.currency)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </SectionCard>

            <SectionCard title="Data quality" description="Gaps and validation notes recorded while processing this trip.">
              <div className="space-y-4 text-sm">
                {details.gaps.length > 0 ? (
                  <ul className="space-y-2">
                    {details.gaps.map((gap) => (
                      <li key={gap.startTime} className="rounded-md bg-secondary px-3 py-2">
                        GPS gap of {gap.minutes} min from {formatTime(gap.startTime)} to {formatTime(gap.endTime)}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {details.warnings.length > 0 ? (
                  <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
                    {details.warnings.map((warning) => (
                      <li key={warning}>{warning}</li>
                    ))}
                  </ul>
                ) : null}
                {details.gaps.length === 0 && details.warnings.length === 0 ? (
                  <p className="text-muted-foreground">{details.gpsQuality === 'unknown' ? 'GPS diagnostics are unavailable for this trip.' : 'No additional diagnostics were recorded for this trip.'}</p>
                ) : null}
              </div>
            </SectionCard>
          </div>
        </div>
      )}
    </DataState>
  );
}
