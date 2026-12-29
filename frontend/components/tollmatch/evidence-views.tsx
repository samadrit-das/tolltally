'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import useSWR from 'swr';
import { TripRouteMap } from '@/components/maps/trip-route-map';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, Pagination, SearchField, SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatDateTime, formatInteger, formatKm } from '@/lib/format';
import { formatTollDateTime, tollEventTimeZone } from '@/lib/toll-time';
import { pathWithQuery, request } from '@/services/http-api';
import { fleetPath, runHref, type DateScope, type Invoice, type Page, type TollEvent, type Trip, type TripDetails } from '@/services/tollmatch-api';
import { InvoiceTable, linkStyle, money, TollEventTable } from './run-views';
import { TollDateForm } from './scope-form';
import { usePagedSearch } from './use-paged-search';

function resultPages<T>(result: Page<T>) {
  return Math.max(1, Math.ceil(result.total / result.limit));
}

export function TollMatchUnit({ id, unit, scope }: { id: string; unit: string; scope: DateScope }) {
  const router = useRouter();
  const tripSearch = usePagedSearch();
  const invoiceSearch = usePagedSearch();
  const trips = useSWR<Page<Trip>>(pathWithQuery(fleetPath(id, `units/${encodeURIComponent(unit)}/trips`), { ...scope, ...tripSearch.filters }), request);
  const invoices = useSWR<Page<Invoice>>(pathWithQuery(fleetPath(id, 'reconciliation'), { ...scope, unit, ...invoiceSearch.filters }), request);

  return <div className="mx-auto max-w-7xl space-y-3">
    <PageHeader compact title={`Unit ${unit}`} actions={<>
      <Link className={`text-sm ${linkStyle}`} href={runHref(id, '', scope, 'units')}>All units</Link>
      <TollDateForm scope={scope} onChange={(next) => {
        tripSearch.setPage(1);
        invoiceSearch.setPage(1);
        router.replace(runHref(id, `/units/${encodeURIComponent(unit)}`, next), { scroll: false });
      }} />
    </>} />
    <SectionCard className="gap-2 py-2" title="Trips" action={<SearchField label="Search unit trips" placeholder="Trip ID or pricing status" value={tripSearch.search} onChange={tripSearch.setSearch} maxLength={128} />}>
      <DataState data={trips.data} error={trips.error} onRetry={() => void trips.mutate()}>
        {(data) => data.items.length === 0 ? <EmptyState title="No trips for this selection" /> : <>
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
          <Pagination page={data.page} pageCount={resultPages(data)} total={data.total} onPageChange={tripSearch.setPage} />
        </>}
      </DataState>
    </SectionCard>
    <SectionCard className="gap-2 py-2" title="Unit invoices" action={<SearchField label="Search unit invoices" placeholder="Transaction, tag, or plaza" value={invoiceSearch.search} onChange={invoiceSearch.setSearch} maxLength={128} />}>
      <DataState data={invoices.data} error={invoices.error} onRetry={() => void invoices.mutate()}>
        {(data) => <>
          <InvoiceTable rows={data.items} id={id} scope={scope} />
          {data.total > 0 && <Pagination page={data.page} pageCount={resultPages(data)} total={data.total} onPageChange={invoiceSearch.setPage} />}
        </>}
      </DataState>
    </SectionCard>
  </div>;
}

function eventMarkers(event: TollEvent, highlighted: boolean) {
  const marker = { calculatedToll: event.amount == null ? null : Number(event.amount), currency: event.currency, highlighted };
  if (Number.isFinite(event.raw?.lat) && Number.isFinite(event.raw?.lng)) {
    return [{ ...marker, lat: event.raw?.lat ?? null, lng: event.raw?.lng ?? null, facilityName: event.plaza_name ?? 'Toll plaza' }];
  }
  return [event.raw?.start ?? event.raw?.entry, event.raw?.end ?? event.raw?.exit]
    .filter((endpoint) => Number.isFinite(endpoint?.lat) && Number.isFinite(endpoint?.lng))
    .map((endpoint) => ({ ...marker, lat: endpoint?.lat ?? null, lng: endpoint?.lng ?? null, facilityName: endpoint?.name ?? 'Toll plaza' }));
}

export type TripEvidence = { evidence?: string; toll_time?: string; toll_event?: string; toll_zone?: string };

function Evidence({ data, id, scope, context }: { data: TripDetails; id: string; scope: DateScope; context: TripEvidence }) {
  const [search, setSearch] = useState('');
  const { trip, gps, gaps, events, invoices } = data;
  const query = search.trim().toLowerCase();
  const visibleEvents = events.filter((event) => !query || [event.plaza_name, event.agency, event.event_id, event.payment_method,
    event.raw?.start?.name, event.raw?.end?.name, event.raw?.entry?.name, event.raw?.exit?.name, ...(event.raw?.tollAgencyAbbr ?? []),
  ].some((field) => field?.toLowerCase().includes(query)));
  const visibleInvoices = invoices.filter((invoice) => !query || [invoice.transaction_id, invoice.tag_no, invoice.agency,
    invoice.entry_plaza, invoice.exit_plaza, invoice.matched_plaza, invoice.status, invoice.match_type,
  ].some((field) => field?.toLowerCase().includes(query)));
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
  const invoiceTime = context.toll_time ? Date.parse(context.toll_time) : NaN;
  const linkedEvent = events.find((event) => event.event_id === context.toll_event);
  const invoiceZone = context.toll_zone || (linkedEvent && tollEventTimeZone(linkedEvent));
  let closestPoint: (typeof route)[number] | undefined;
  let closestTimeDifference = 5 * 60 * 1000;
  for (const point of route) {
    const difference = Math.abs(Date.parse(point.timestamp) - invoiceTime);
    if (difference <= closestTimeDifference) {
      closestPoint = point;
      closestTimeDifference = difference;
    }
  }
  const tolls = events.flatMap((event) => eventMarkers(event, event.event_id === context.toll_event));

  return <>
    <PageHeader compact title={`Trip evidence · Unit ${trip.vehicle_id}`} description={trip.trip_id} actions={<>
      <SearchField label="Search trip tolls and invoices" placeholder="Plaza, transaction, or tag" value={search} onChange={setSearch} />
      <Link href={runHref(id, `/units/${encodeURIComponent(trip.vehicle_id)}`, scope)} className={`text-sm ${linkStyle}`}>Back to unit {trip.vehicle_id}</Link>
    </>} />
    <SectionCard className="gap-2 py-2" title="Trip GPS" description={context.evidence === 'linked'
      ? 'TollMatch linked the invoice to a calculated toll passage on this trip.'
      : context.evidence === 'covering' ? 'The invoice time falls within this trip. Use the route to check where the truck was traveling.' : undefined}>
      {Number.isFinite(invoiceTime) && <p className="mb-2 text-xs text-muted-foreground">Invoice time {formatTollDateTime(context.toll_time ?? null, invoiceZone)}{closestPoint ? ' · Nearest GPS point marked in purple' : ''}</p>}
      {route.length ? <TripRouteMap route={route} gaps={mapGaps} tolls={tolls} focusPoint={closestPoint} />
        : <EmptyState title="GPS trace unavailable for this trip" description="The calculated toll events and linked invoice lines are listed below." />}
    </SectionCard>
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
    <SectionCard title="Calculated toll events"><TollEventTable rows={visibleEvents} id={id} scope={scope} /></SectionCard>
    <SectionCard title="Linked invoice lines"><InvoiceTable rows={visibleInvoices} id={id} scope={scope} /></SectionCard>
  </>;
}

export function TollMatchTrip({ id, tripId, scope, context }: { id: string; tripId: string; scope: DateScope; context: TripEvidence }) {
  const result = useSWR<TripDetails>(fleetPath(id, `trips/${encodeURIComponent(tripId)}`), request);
  return <div className="mx-auto max-w-7xl space-y-5">
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => <Evidence data={data} id={id} scope={scope} context={context} />}
    </DataState>
  </div>;
}
