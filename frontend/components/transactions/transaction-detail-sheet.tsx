'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';
import { DataState } from '@/components/shared/data-state';
import { isHttpMode } from '@/services/api';
import { Button } from '@/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { formatCurrency } from '@/lib/format';
import { formatTollDateTime, formatTollTransactionTime, locationTimeZone } from '@/lib/toll-time';
import type { TollRates, TollTransaction } from '@/types';
import { TOLL_TYPE_LABEL } from './transactions-view';

const RATE_LABELS: Record<keyof TollRates, string> = {
  tag: 'Tag rate',
  cash: 'Cash rate',
  plate: 'Plate rate',
  expressLane: 'Express lane rate',
};

interface TransactionDetailSheetProps {
  open: boolean;
  toll?: TollTransaction;
  error?: unknown;
  onRetry: () => void;
  vehicleName?: string;
  onOpenChange: (open: boolean) => void;
}

export function TransactionDetailSheet({ open, toll, error, onRetry, vehicleName, onOpenChange }: TransactionDetailSheetProps) {
  const rates = toll
    ? (Object.keys(RATE_LABELS) as Array<keyof TollRates>).flatMap((key) => {
        const rate = toll.rates[key];
        return rate === undefined ? [] : [{ key, label: RATE_LABELS[key], rate }];
      })
    : [];

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-md">
        {!toll && <SheetHeader><SheetTitle>Toll transaction</SheetTitle></SheetHeader>}
        <DataState data={toll} error={error} onRetry={onRetry} rows={4} loadingLabel="Loading toll transaction">
          {(toll) => (
          <>
            <SheetHeader>
              <SheetTitle>{toll.facilityName}</SheetTitle>
              <SheetDescription>
                {toll.road} · {formatTollTransactionTime(toll)}
              </SheetDescription>
            </SheetHeader>

            <div className="space-y-6 px-4 pb-6">
              <dl className="grid grid-cols-2 gap-4 text-sm">
                <Detail label="Amount" value={formatCurrency(toll.calculatedToll, toll.currency)} />
                <Detail label="Status" value={toll.status === 'uncertain' ? 'Uncertain' : 'Calculated'} />
                <Detail label="Vehicle" value={vehicleName ?? toll.vehicleId} />
                {isHttpMode ? <Detail label="Charge basis" value={toll.chargeBasis ?? "—"} /> : <Detail label="Detection" value={toll.detection} />}
                <Detail label="Toll type" value={TOLL_TYPE_LABEL[toll.tollType]} />
                <Detail label="Entry → exit" value={`${toll.entryName} → ${toll.exitName}`} />
                {toll.entryTime && <Detail label="Local entry time" value={formatTollDateTime(toll.entryTime, locationTimeZone(toll.entryLocation))} />}
                {toll.exitTime && <Detail label="Local exit time" value={formatTollDateTime(toll.exitTime, locationTimeZone(toll.exitLocation))} />}
              </dl>

              {!isHttpMode && <section aria-labelledby="rates-heading" className="space-y-2">
                <h3 id="rates-heading" className="text-sm font-semibold">
                  Published rates
                </h3>
                {rates.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No rate table is attached to this facility.</p>
                ) : (
                  <ul className="divide-y divide-border rounded-lg border border-border text-sm">
                    {rates.map((item) => (
                      <li key={item.key} className="flex justify-between px-3 py-2">
                        <span>{item.label}</span>
                        <span className="tabular-nums">{formatCurrency(item.rate, toll.currency)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>}

              <Button variant="outline" nativeButton={false} render={<Link href={`/trips/${toll.tripId}`} />}>
                Open related trip
              </Button>
            </div>
          </>
          )}
        </DataState>
      </SheetContent>
    </Sheet>
  );
}

function Detail({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-medium text-foreground">{value}</dd>
    </div>
  );
}
