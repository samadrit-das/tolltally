'use client';

import Link from 'next/link';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { TollPriceScenarios } from '@/components/shared/toll-price-scenarios';
import { TollTrendChart } from '@/components/charts/toll-trend-chart';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { useVehicle } from '@/hooks/use-tolltally';
import { formatCostPerKm, formatCurrency, formatDateTime, formatInteger, formatKm } from '@/lib/format';
import type { Severity } from '@/types';

const SEVERITY_TONE: Record<Severity, Tone> = {
  none: 'mint',
  low: 'yellow',
  medium: 'peach',
  high: 'pink',
};

interface VehicleDetailSheetProps {
  vehicleId: string | null;
  onOpenChange: (open: boolean) => void;
}

export function VehicleDetailSheet({ vehicleId, onOpenChange }: VehicleDetailSheetProps) {
  const vehicle = useVehicle(vehicleId);

  return (
    <Sheet open={vehicleId !== null} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        <DataState data={vehicle.data} error={vehicle.error} onRetry={() => void vehicle.mutate()} rows={6} loadingLabel="Loading unit">
          {(details) => (
            <>
              <SheetHeader>
                <SheetTitle>{details.name}</SheetTitle>
                <SheetDescription>
                  {[details.vehicleType, details.axles && `${details.axles}-axle`, details.sizeClass, details.lengthFt !== null && `${details.lengthFt} ft`].filter(Boolean).join(' · ') || details.id}
                </SheetDescription>
              </SheetHeader>

              <div className="space-y-6 px-4 pb-6">
                <dl className="grid grid-cols-2 gap-4 text-sm">
                  <Stat label="Trips" value={formatInteger(details.totalTrips)} />
                  <Stat label="Distance" value={formatKm(details.totalDistanceKm)} />
                  <Stat label="Selected toll charges" value={formatCurrency(details.tollExpense, details.currency, details.costs)} />
                  <Stat label="Cost per km" value={formatCostPerKm(details.costPerKm, details.currency)} />
                  <Stat label="Crossings" value={formatInteger(details.tollCount)} />
                  <Stat label="Last trip" value={details.lastTripAt ? formatDateTime(details.lastTripAt) : '—'} />
                  <Stat label="Last GPS fix" value={formatDateTime(details.gpsHealth.lastAvailableAt)} />
                </dl>
                <TollPriceScenarios prices={details.pricingScenarios} />

                <SectionCard title="Toll spend trend">
                  <TollTrendChart points={details.trend} />
                </SectionCard>

                <SectionCard title="Costliest roads">
                  {details.topRoads.length === 0 ? (
                    <EmptyState title="No road costs for this unit" />
                  ) : (
                    <ul className="divide-y divide-border text-sm">
                      {details.topRoads.map((road) => (
                        <li key={`${road.currency}-${road.road}`} className="flex justify-between gap-3 py-2">
                          <span className="truncate">{road.road}</span>
                          <span className="shrink-0 tabular-nums">{formatCurrency(road.totalCost, road.currency)}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </SectionCard>

                <SectionCard title="Recent trips">
                  {details.recentTrips.length === 0 ? (
                    <EmptyState title="No trips in this period" />
                  ) : (
                    <ul className="divide-y divide-border text-sm">
                      {details.recentTrips.map((trip) => (
                        <li key={trip.id} className="py-2">
                          <Link href={`/trips/${trip.id}`} className="block hover:text-primary">
                            <span className="font-medium">
                              {trip.originName} → {trip.destinationName}
                            </span>
                            <span className="block text-xs text-muted-foreground">
                              {formatDateTime(trip.startTime)} · {formatCurrency(trip.tollCost, trip.currency, trip.costs)}
                            </span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </SectionCard>

                <SectionCard title="GPS health">
                  <div className="space-y-2 text-sm">
                    <StatusBadge tone={SEVERITY_TONE[details.gpsHealth.severity]}>
                      {details.gpsHealth.status === 'healthy' ? 'Healthy' : details.gpsHealth.status === 'unknown' ? 'Unknown' : details.gpsHealth.issueType}
                    </StatusBadge>
                    <p className="text-muted-foreground">{details.gpsHealth.explanation}</p>
                  </div>
                </SectionCard>
              </div>
            </>
          )}
        </DataState>
      </SheetContent>
    </Sheet>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-medium tabular-nums">{value}</dd>
    </div>
  );
}
