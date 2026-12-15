'use client';

import Link from 'next/link';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { TripDetailView } from './trip-detail-view';

export function TripDetailPanel({ tripId, onClose }: { tripId: string | null; onClose: () => void }) {
  return (
    <Sheet open={tripId !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-4xl">
        <SheetHeader className="border-b px-5 pr-14">
          <SheetTitle>Trip details</SheetTitle>
          <SheetDescription>
            {tripId && <Link className="underline underline-offset-4" href={`/trips/${encodeURIComponent(tripId)}`}>Open full trip page</Link>}
          </SheetDescription>
        </SheetHeader>
        {tripId && <div className="px-5 pb-6"><TripDetailView key={tripId} tripId={tripId} embedded /></div>}
      </SheetContent>
    </Sheet>
  );
}
