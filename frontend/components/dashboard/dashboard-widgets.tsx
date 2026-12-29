'use client';

import Link from 'next/link';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { useExpensiveRoads, useFlaggedTrips, useGpsHealth, useTolls, useTrips, useVehicleConfig } from '@/hooks/use-tolltally';
import { formatCurrency, formatDateTime, formatPercent } from '@/lib/format';
import { formatTollTransactionTime } from '@/lib/toll-time';
import { isHttpMode } from '@/services/api';
import type { GpsHealthReport, Severity } from '@/types';

const SEVERITY_TONE: Record<Severity, Tone> = {
  none: 'mint',
  low: 'yellow',
  medium: 'peach',
  high: 'pink',
};

export function DashboardActivityGrid() {
  return (
    <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
      <RecentTransactionsCard />
      <RecentTripsCard />
      <FlaggedTripsCard />
      <TopRoadsCard />
      <GpsHealthCard />
    </div>
  );
}

function RecentTransactionsCard() {
  const tolls = useTolls({ pageSize: 5, sortBy: 'timestamp', sortDir: 'desc' });
  return (
    <SectionCard
      title="Recent transactions"
      description="Latest calculated tolls."
      action={
        <Button variant="link" nativeButton={false} render={<Link href="/transactions" />}>
          View all
        </Button>
      }
    >
      <DataState data={tolls.data} error={tolls.error} onRetry={() => void tolls.mutate()} rows={4} loadingLabel="Loading transactions">
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title="No transactions in this period" />
          ) : (
            <ul className="divide-y divide-border">
              {page.items.map((toll) => (
                <li key={toll.id} className="flex items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{toll.facilityName}</p>
                    <p className="text-xs text-muted-foreground">{formatTollTransactionTime(toll)}</p>
                  </div>
                  <span className="shrink-0 text-sm font-semibold tabular-nums">{formatCurrency(toll.calculatedToll, toll.currency)}</span>
                </li>
              ))}
            </ul>
          )
        }
      </DataState>
    </SectionCard>
  );
}

function RecentTripsCard() {
  const trips = useTrips({ pageSize: 5, sortBy: 'startTime', sortDir: 'desc' });
  const vehicles = useVehicleConfig();
  const names = new Map(vehicles.data?.map((vehicle) => [vehicle.id, vehicle.name]));
  return (
    <SectionCard
      title="Recent trips"
      description="Latest GPS-derived trips."
      action={
        <Button variant="link" nativeButton={false} render={<Link href="/trips" />}>
          View all
        </Button>
      }
    >
      <DataState data={trips.data} error={trips.error} onRetry={() => void trips.mutate()} rows={4} loadingLabel="Loading trips">
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title="No trips in this period" />
          ) : (
            <ul className="divide-y divide-border">
              {page.items.map((trip) => (
                <li key={trip.id} className="py-3">
                  <Link href={`/trips/${encodeURIComponent(trip.id)}`} className="block rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none">
                    <p className="text-sm font-medium text-link hover:underline">
                      {trip.originName} → {trip.destinationName}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {names.get(trip.vehicleId) ?? `Truck ending ${trip.vehicleId.slice(-4)}`} · {formatDateTime(trip.startTime)} · {formatCurrency(trip.tollCost, trip.currency, trip.costs)}
                    </p>
                  </Link>
                </li>
              ))}
            </ul>
          )
        }
      </DataState>
    </SectionCard>
  );
}

function FlaggedTripsCard() {
  const flagged = useFlaggedTrips();
  const vehicles = useVehicleConfig();
  const names = new Map(vehicles.data?.map((vehicle) => [vehicle.id, vehicle.name]));
  return (
    <SectionCard title={isHttpMode ? "Failed toll calculations" : "Flagged trips"} description="Trips that need review before totals are final.">
      <DataState data={flagged.data} error={flagged.error} onRetry={() => void flagged.mutate()} rows={3} loadingLabel="Loading flagged trips">
        {(trips) =>
          trips.length === 0 ? (
            <EmptyState title={isHttpMode ? "No failed calculations" : "No flagged trips"} />
          ) : (
            <ul className="divide-y divide-border">
              {trips.slice(0, 5).map((trip) => (
                <li key={trip.id} className="py-3">
                  <Link href={`/trips/${encodeURIComponent(trip.id)}`} className="block rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none">
                    <p className="text-sm font-medium text-link hover:underline">{trip.originName} → {trip.destinationName}</p>
                    <p className="text-xs text-muted-foreground">{names.get(trip.vehicleId) ?? `Truck ending ${trip.vehicleId.slice(-4)}`} · {trip.flagReason ?? 'Needs review'}</p>
                  </Link>
                </li>
              ))}
            </ul>
          )
        }
      </DataState>
    </SectionCard>
  );
}

function TopRoadsCard() {
  const roads = useExpensiveRoads();
  return (
    <SectionCard
      title="Costliest roads"
      description="Roads with the largest share of toll spend."
      action={
        <Button variant="link" nativeButton={false} render={<Link href="/transactions" />}>
          View transactions
        </Button>
      }
    >
      <DataState data={roads.data} error={roads.error} onRetry={() => void roads.mutate()} rows={4} loadingLabel="Loading roads">
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState title="No road costs in this period" />
          ) : (
            <ul className="space-y-4">
              {rows.slice(0, 5).map((road) => (
                <li key={`${road.currency}-${road.road}`} className="space-y-1.5">
                  <div className="flex items-center justify-between gap-3 text-sm">
                    <span className="truncate font-medium">{road.road}</span>
                    <span className="shrink-0 tabular-nums text-muted-foreground">
                      {formatCurrency(road.totalCost, road.currency)} · {formatPercent(road.shareOfSpend)}
                    </span>
                  </div>
                  <div className="h-2 overflow-hidden rounded-full bg-secondary">
                    <div
                      className="h-full rounded-full bg-primary"
                      style={{ width: `${Math.min(100, road.shareOfSpend)}%` }}
                      aria-hidden
                    />
                  </div>
                </li>
              ))}
            </ul>
          )
        }
      </DataState>
    </SectionCard>
  );
}

function GpsHealthCard() {
  const vehicles = useVehicleConfig();
  const names = new Map(vehicles.data?.map((vehicle) => [vehicle.id, vehicle.name]));
  const health = useGpsHealth();
  return (
    <SectionCard title="GPS health" description="Vehicles with data gaps or invalid points.">
      <DataState data={health.data} error={health.error} onRetry={() => void health.mutate()} rows={3} loadingLabel="Loading GPS health">
        {(reports) => {
          const warnings = reports.filter((report: GpsHealthReport) => report.status === 'warning');
          return warnings.length === 0 ? (
            <EmptyState title={reports.some((report) => report.status === 'unknown') ? "No warnings in available GPS diagnostics" : "All vehicles report healthy GPS"} />
          ) : (
            <ul className="divide-y divide-border">
              {warnings.slice(0, 5).map((report) => (
                <li key={report.vehicleId} className="space-y-1 py-3">
                  <div className="flex items-center justify-between gap-3">
                    <span className="truncate text-sm font-medium">{names.get(report.vehicleId) ?? report.vehicleName}</span>
                    <StatusBadge tone={SEVERITY_TONE[report.severity]}>{report.issueType}</StatusBadge>
                  </div>
                  <p className="text-xs text-muted-foreground">{report.explanation}</p>
                </li>
              ))}
            </ul>
          );
        }}
      </DataState>
    </SectionCard>
  );
}
