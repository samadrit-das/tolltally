'use client';

import Link from 'next/link';
import { useState } from 'react';
import useSWR from 'swr';
import { TripRouteMap } from '@/components/maps/trip-route-map';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, Pagination, SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatDateTime, formatInteger, formatKm } from '@/lib/format';
import { pathWithQuery, request } from '@/services/http-api';
import { fleetPath, runHref, type DateScope, type Invoice, type Page, type TollEvent, type Trip, type TripDetails } from '@/services/tollmatch-api';
import { InvoiceTable, linkStyle, money, TollEventTable } from './run-views';

function resultPages<T>(result: Page<T>) {
  return Math.max(1, Math.ceil(result.total / result.limit));
}

export function TollMatchUnit({ id, unit, scope }: { id: string; unit: string; scope: DateScope }) {
  const [page, setPage] = useState(1);
  const [invoicePage, setInvoicePage] = useState(1);
  const trips = useSWR<Page<Trip>>(pathWithQuery(fleetPath(id, `units/${encodeURIComponent(unit)}/trips`), { ...scope, page }), request);
  const invoices = useSWR<Page<Invoice>>(pathWithQuery(fleetPath(id, 'reconciliation'), { ...scope, unit, page: invoicePage }), request);

  return <div className="mx-auto max-w-7xl space-y-5">
    <Link className={linkStyle} href={runHref(id, '', scope, 'units')}>Back to units</Link>
    <PageHeader title={`Unit ${unit}`} description="Trips and invoice comparisons for the selected toll date range." />
    <SectionCard title="Trips" description="Mismatch counts include invoice lines linked to each trip. The invoice table includes lines without a trip link.">
      <DataState data={trips.data} error={trips.error} onRetry={() => void trips.mutate()}>
        {(data) => data.items.length === 0 ? <EmptyState title="No trips for this unit in the selected range" /> : <>
          <Table>
            <TableHeader><TableRow>{['Trip start', 'Trip end', 'Distance', 'Calculated tolls', 'Linked mismatches', 'Pricing', ''].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
            <TableBody>{data.items.map((trip) => <TableRow key={trip.trip_id}>
              <TableCell>{formatDateTime(trip.start)}</TableCell><TableCell>{formatDateTime(trip.end)}</TableCell>
              <TableCell>{formatKm(trip.distance_km)}</TableCell><TableCell>{money(trip.calculated_cost)}</TableCell>
              <TableCell>{formatInteger(trip.reconciliation?.mismatch_count ?? 0)}</TableCell>
              <TableCell><StatusBadge tone={trip.pricing_status === 'completed' ? 'mint' : 'neutral'}>{trip.pricing_status ?? 'Unknown'}</StatusBadge></TableCell>
              <TableCell><Link className={linkStyle} href={runHref(id, `/trips/${encodeURIComponent(trip.trip_id)}`, scope)}>View trip</Link></TableCell>
            </TableRow>)}</TableBody>
          </Table>
          <Pagination page={data.page} pageCount={resultPages(data)} total={data.total} onPageChange={setPage} />
        </>}
      </DataState>
    </SectionCard>
    <SectionCard title="Unit invoices">
      <DataState data={invoices.data} error={invoices.error} onRetry={() => void invoices.mutate()}>
        {(data) => <>
          <InvoiceTable rows={data.items} id={id} scope={scope} />
          {data.total > 0 && <Pagination page={data.page} pageCount={resultPages(data)} total={data.total} onPageChange={setInvoicePage} />}
        </>}
      </DataState>
    </SectionCard>
  </div>;
}

function eventMarkers(event: TollEvent) {
  const marker = { calculatedToll: event.amount == null ? null : Number(event.amount), currency: event.currency };
  if (Number.isFinite(event.raw?.lat) && Number.isFinite(event.raw?.lng)) {
    return [{ ...marker, lat: event.raw?.lat ?? null, lng: event.raw?.lng ?? null, facilityName: event.plaza_name ?? 'Toll plaza' }];
  }
  return [event.raw?.start, event.raw?.end]
    .filter((endpoint) => Number.isFinite(endpoint?.lat) && Number.isFinite(endpoint?.lng))
    .map((endpoint) => ({ ...marker, lat: endpoint?.lat ?? null, lng: endpoint?.lng ?? null, facilityName: endpoint?.name ?? 'Toll plaza' }));
}

function Evidence({ data, id, scope }: { data: TripDetails; id: string; scope: DateScope }) {
  const { trip, gps, gaps, events, invoices } = data;
  const mapGaps = gaps.filter((gap) => gap.previous_coordinates?.length === 2 && gap.next_coordinates?.length === 2).map((gap) => ({
    startTime: new Date(gap.previous_timestamp).toISOString(),
    endTime: new Date(gap.next_timestamp).toISOString(),
    minutes: gap.duration_seconds / 60,
    from: { lat: gap.previous_coordinates[1], lng: gap.previous_coordinates[0] },
    to: { lat: gap.next_coordinates[1], lng: gap.next_coordinates[0] },
    possibleMissedToll: gap.possible_missed_toll,
  }));
  const gapEnds = new Set(mapGaps.map((gap) => gap.endTime));
  const route = gps.map((point) => {
    const timestamp = new Date(point.timestamp).toISOString();
    return { ...point, timestamp, afterGap: gapEnds.has(timestamp) };
  });

  return <>
    <Link href={runHref(id, `/units/${encodeURIComponent(trip.vehicle_id)}`, scope)} className={linkStyle}>Back to unit {trip.vehicle_id}</Link>
    <PageHeader title={`Trip evidence · Unit ${trip.vehicle_id}`} description={trip.trip_id} />
    <dl className="grid gap-4 rounded-xl border bg-card p-5 text-sm sm:grid-cols-2 lg:grid-cols-4">
      <div><dt className="text-muted-foreground">Start</dt><dd>{formatDateTime(trip.start)}</dd></div>
      <div><dt className="text-muted-foreground">End</dt><dd>{formatDateTime(trip.end)}</dd></div>
      <div><dt className="text-muted-foreground">Distance</dt><dd>{formatKm(trip.distance_km)}</dd></div>
      <div><dt className="text-muted-foreground">Calculated tolls</dt><dd>{money(trip.calculated_cost)}</dd></div>
      <div><dt className="text-muted-foreground">GPS points in view</dt><dd>{formatInteger(gps.length)}</dd></div>
      <div><dt className="text-muted-foreground">Toll events</dt><dd>{formatInteger(events.length)}</dd></div>
      <div><dt className="text-muted-foreground">Pricing vehicle type</dt><dd>{trip.tollguru_type ?? trip.vehicle_class ?? '—'}</dd></div>
      <div><dt className="text-muted-foreground">Pricing status</dt><dd>{[trip.pricing_status, trip.pricing_reason].filter(Boolean).join(' · ') || '—'}</dd></div>
    </dl>
    <SectionCard title="Trip map" description="Blue marks the GPS trace, orange marks calculated plazas, and red marks GPS gaps and flagged possible missed tolls.">
      {route.length ? <TripRouteMap route={route} gaps={mapGaps} tolls={events.flatMap(eventMarkers)} /> : <EmptyState title="GPS trace unavailable for this trip" />}
    </SectionCard>
    <SectionCard title="GPS gaps">
      {gaps.length === 0 ? <EmptyState title="No GPS gaps recorded for this trip" /> : <Table>
        <TableHeader><TableRow>{['Gap start', 'Gap end', 'Duration', 'Nearby plazas', 'Evidence'].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{gaps.map((gap) => <TableRow key={gap.gap_id}>
          <TableCell>{formatDateTime(gap.previous_timestamp)}</TableCell><TableCell>{formatDateTime(gap.next_timestamp)}</TableCell>
          <TableCell>{(gap.duration_seconds / 60).toFixed(1)} min</TableCell><TableCell>{gap.nearby_plaza_ids?.join(', ') || '—'}</TableCell>
          <TableCell>{gap.possible_missed_toll ? <StatusBadge tone="pink">Possible missed toll</StatusBadge> : 'GPS gap'}</TableCell>
        </TableRow>)}</TableBody>
      </Table>}
    </SectionCard>
    <SectionCard title="Calculated toll events"><TollEventTable rows={events} id={id} scope={scope} /></SectionCard>
    <SectionCard title="Linked invoice lines"><InvoiceTable rows={invoices} id={id} scope={scope} /></SectionCard>
  </>;
}

export function TollMatchTrip({ id, tripId, scope }: { id: string; tripId: string; scope: DateScope }) {
  const result = useSWR<TripDetails>(fleetPath(id, `trips/${encodeURIComponent(tripId)}`), request);
  return <div className="mx-auto max-w-7xl space-y-5">
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => <Evidence data={data} id={id} scope={scope} />}
    </DataState>
  </div>;
}
