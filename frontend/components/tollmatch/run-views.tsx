'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowUpRight, Download } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, Pagination, SearchField, SectionCard, SortableHead, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatCurrency, formatDateTime, formatInteger } from '@/lib/format';
import { formatTollDateTime, invoiceTimeZone, tollEventTimeZone } from '@/lib/toll-time';
import { pathWithQuery, request } from '@/services/http-api';
import { exportUrl, fleetPath, matchTypes, runHref, type Amount, type DateScope, type Invoice, type Page, type Quality, type Run, type Summary, type TollEvent, type Totals } from '@/services/tollmatch-api';
import { TollDateForm } from './scope-form';
import { usePagedSearch } from './use-paged-search';

type View = 'mismatches' | 'reconciliation' | 'units' | 'quality' | 'unbilled';
type Sort = 'date' | 'type' | 'amount' | 'unit';

const views: { value: View; label: string }[] = [
  { value: 'mismatches', label: 'Mismatches' },
  { value: 'reconciliation', label: 'All invoices' },
  { value: 'units', label: 'Units' },
  { value: 'quality', label: 'Data quality' },
  { value: 'unbilled', label: 'Unbilled tolls' },
];

const mismatchTypes = new Set([
  'duplicate', 'misread', 'max-toll', 'unmatched', 'unassigned', 'non-optimal-tag',
  'plate-overcharge', 'overpaid', 'violation', 'off-policy', 'express-overcharge',
  'misclassification', 'potential-misuse',
]);
const reconciliationRefresh = { refreshInterval: 15_000 };
export const linkStyle = 'font-medium text-link underline-offset-4 hover:underline';
export const money = (value: Amount | undefined, currency: string | null = 'USD') =>
  formatCurrency(value == null || !Number.isFinite(Number(value)) ? null : Number(value), currency);

function Pager<T>({ result, onChange }: { result: Page<T>; onChange: (page: number) => void }) {
  return <Pagination page={result.page} pageCount={Math.max(1, Math.ceil(result.total / result.limit))} total={result.total} onPageChange={onChange} />;
}

export function TollMatchRuns() {
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const { data, error, mutate } = useSWR<Page<Run>>(pathWithQuery('/tollmatch/fleets', filters), request, reconciliationRefresh);

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader title="TollMatch run history" description="Open a saved run to review its invoices, units, and GPS evidence."
        actions={<Link href="/tollmatch" className={linkStyle}>TollMatch overview</Link>} />
      <SectionCard title="Pipeline runs" action={<SearchField label="Search runs" placeholder="Run ID or status" value={search} onChange={setSearch} maxLength={128} />}>
        <DataState data={data} error={error} onRetry={() => void mutate()}>
          {(result) => result.items.length === 0 ? <EmptyState title={filters.search ? 'No runs match your search' : 'No reconciliation runs'} /> : <>
            <Table>
              <TableHeader><TableRow>{['Run', 'Started', 'Status', 'Invoices', 'Trips', ''].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
              <TableBody>{result.items.map((run) => (
                <TableRow key={run.run_id}>
                  <TableCell><Link className={linkStyle} href={runHref(run.run_id)}>{run.run_id}</Link></TableCell>
                  <TableCell>{formatDateTime(run.started_at ?? null)}</TableCell>
                  <TableCell><StatusBadge tone={run.status === 'completed' ? 'mint' : run.status === 'failed' ? 'pink' : 'neutral'}>{run.status ?? run.stage ?? 'Unknown'}</StatusBadge></TableCell>
                  <TableCell>{formatInteger(run.statistics?.invoice_count ?? null)}</TableCell>
                  <TableCell>{formatInteger(run.statistics?.trip_count ?? null)}</TableCell>
                  <TableCell><Link href={runHref(run.run_id)} aria-label={`Open run ${run.run_id}`} className={linkStyle}><ArrowUpRight className="size-4" /></Link></TableCell>
                </TableRow>
              ))}</TableBody>
            </Table>
            <Pager result={result} onChange={setPage} />
          </>}
        </DataState>
      </SectionCard>
    </div>
  );
}

export function TollMatchRun({ id, initialScope, initialView }: { id: string; initialScope: DateScope; initialView?: string }) {
  const router = useRouter();
  const [scope, setScope] = useState(initialScope);
  const [view, setView] = useState<View>(views.find((item) => item.value === initialView)?.value ?? 'mismatches');
  const { data } = useSWR<Summary>(fleetPath(id, 'summary'), request, reconciliationRefresh);
  const run = data?.run;

  function change(next: DateScope, nextView: View) {
    setScope(next);
    setView(nextView);
    router.replace(runHref(id, '', next, nextView), { scroll: false });
  }

  return (
    <div className="mx-auto max-w-7xl space-y-3">
      <PageHeader compact title={views.find((item) => item.value === view)?.label ?? 'Invoices'} actions={<>
        {(view === 'mismatches' || view === 'reconciliation') && <>
          <Button size="sm" variant="outline" onClick={() => change(scope, view === 'mismatches' ? 'reconciliation' : 'mismatches')}>
            {view === 'mismatches' ? 'All invoices' : 'Mismatches'}
          </Button>
          <a href={exportUrl(id, scope)} className="inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium hover:bg-muted"><Download className="size-3.5" aria-hidden /> Export CSV</a>
        </>}
        <TollDateForm scope={scope} onChange={(next) => change(next, view)} />
      </>} />
      {run && run.status !== 'completed' &&
        <p role="status" className="rounded-lg border bg-card px-3 py-1.5 text-sm">Run status: {run.stage ?? run.status ?? 'Unknown'}{run.error ? ` · ${run.error}` : ''}</p>}
      <RunSection key={JSON.stringify([view, scope.from, scope.to])} id={id} view={view} scope={scope} />
      {run && <details className="rounded-lg border bg-card px-3 py-2 text-sm">
        <summary className="cursor-pointer font-medium">Run details</summary>
        <dl className="mt-3 grid gap-2 sm:grid-cols-2">
          <div><dt className="text-muted-foreground">Run</dt><dd>{id}</dd></div>
          <div><dt className="text-muted-foreground">Started</dt><dd>{formatDateTime(run.started_at ?? null)}</dd></div>
          <div><dt className="text-muted-foreground">Completed</dt><dd>{formatDateTime(run.completed_at ?? null)}</dd></div>
          <div><dt className="text-muted-foreground">Trips priced</dt><dd>{formatInteger(run.pricing_summary?.completed ?? null)}</dd></div>
          <div><dt className="text-muted-foreground">Incomplete pricing</dt><dd>{formatInteger(run.pricing_summary?.incomplete ?? null)}</dd></div>
          {Object.entries(run.inputs ?? {}).map(([key, value]) => <div key={key}><dt className="text-muted-foreground">{key.replaceAll('_', ' ')}</dt><dd className="break-all">{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></div>)}
        </dl>
      </details>}
    </div>
  );
}

function RunSection({ id, view, scope }: { id: string; view: View; scope: DateScope }) {
  if (view === 'mismatches' || view === 'reconciliation') return <InvoiceView id={id} scope={scope} mismatches={view === 'mismatches'} />;
  if (view === 'units') return <Units id={id} scope={scope} />;
  if (view === 'quality') return <QualityView id={id} scope={scope} />;
  return <UnbilledView id={id} scope={scope} />;
}

function InvoiceView({ id, scope, mismatches }: { id: string; scope: DateScope; mismatches: boolean }) {
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const [matchType, setMatchType] = useState('');
  const [sort, setSort] = useState<Sort>('date');
  const [direction, setDirection] = useState<'asc' | 'desc'>('desc');
  const options = mismatches ? matchTypes.filter(({ key }) => mismatchTypes.has(key)) : matchTypes;
  const result = useSWR<Page<Invoice>>(pathWithQuery(fleetPath(id, mismatches ? 'mismatches' : 'reconciliation'), { ...scope, ...filters, match_types: matchType, sort, direction }), request, reconciliationRefresh);
  return (
    <SectionCard className="gap-2 py-2" title={mismatches ? 'Invoice mismatches' : 'Invoice transactions'} action={
      <div className="flex flex-wrap items-center justify-end gap-2">
        <div className="w-56 max-w-full"><SearchField label="Search invoices" placeholder="Transaction, tag, unit, or plaza" value={search} onChange={setSearch} maxLength={128} /></div>
        <label className="flex items-center gap-2 text-sm">Match type
          <select className="rounded-md border bg-background px-2 py-1.5" value={matchType} onChange={(event) => {
            setMatchType(event.target.value);
            setPage(1);
          }}>
            <option value="">All</option>
            {options.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
      </div>
    }>
      <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
        {(data) => <>
          <InvoiceTable rows={data.items} id={id} scope={scope} head={(field, label) => (
            <SortableHead label={label} active={sort === field} direction={direction} onSort={() => {
              setDirection(sort === field && direction === 'asc' ? 'desc' : 'asc');
              setSort(field);
              setPage(1);
            }} />
          )} />
          {data.total > 0 && <Pager result={data} onChange={setPage} />}
        </>}
      </DataState>
    </SectionCard>
  );
}

export function InvoiceTable({ rows, id, scope, head }: {
  rows: Invoice[];
  id: string;
  scope: DateScope;
  head?: (field: Sort, label: string) => ReactNode;
}) {
  if (!rows.length) return <EmptyState title="No invoice lines for this selection" />;
  const header = head ?? ((_field: Sort, label: string) => <TableHead>{label}</TableHead>);
  return (
    <Table>
      <TableHeader><TableRow>{header('date', 'Local toll time')}<TableHead>Transaction</TableHead><TableHead>Tag No.</TableHead>{header('unit', 'Unit')}<TableHead>Trip</TableHead><TableHead>Agency / plaza</TableHead>{header('type', 'Status')}{header('amount', 'Billed')}<TableHead>Calculated</TableHead><TableHead>Delta</TableHead></TableRow></TableHeader>
      <TableBody>{rows.map((row) => (
        <TableRow key={row.record_id}>
          <TableCell>{formatTollDateTime(row.toll_timestamp, invoiceTimeZone(row))}</TableCell>
          <TableCell className="align-top">
            <details>
              <summary className="cursor-pointer font-medium">{row.transaction_id}</summary>
              <dl className="mt-2 max-w-60 space-y-1 whitespace-normal text-xs text-muted-foreground">
                <div><dt className="inline font-medium">Posting date · </dt><dd className="inline">{row.posting_date?.slice(0, 10) || '—'}</dd></div>
                <div><dt className="inline font-medium">Matched plaza · </dt><dd className="inline">{row.matched_plaza || '—'}</dd></div>
                {row.match_type && <div><dt className="inline font-medium">Invoice billing method · </dt><dd className="inline">{row.invoice_payment_method === 'tag' ? 'Tag' : row.invoice_payment_method === 'plate' ? 'License plate' : 'Unknown'}</dd></div>}
                {row.tag_rate != null && <div><dt className="inline font-medium">Reference tag rate · </dt><dd className="inline">{money(row.tag_rate)}</dd></div>}
                {row.plate_rate != null && <div><dt className="inline font-medium">Reference plate rate · </dt><dd className="inline">{money(row.plate_rate)}</dd></div>}
                {row.official_rate_status && <div><dt className="inline font-medium">Official rate check · </dt><dd className="inline">{row.official_rate_status.replaceAll('_', ' ')}</dd></div>}
                {row.official_tag_rate != null && <div><dt className="inline font-medium">Published tag rate · </dt><dd className="inline">{money(row.official_tag_rate)}</dd></div>}
                {row.official_plate_rate != null && <div><dt className="inline font-medium">Published plate rate · </dt><dd className="inline">{money(row.official_plate_rate)}</dd></div>}
                {row.official_rate_delta != null && <div><dt className="inline font-medium">Billed minus published rate · </dt><dd className="inline">{money(row.official_rate_delta)}</dd></div>}
                {row.official_rate_sources?.split(' | ').filter((url) => url.startsWith('https://')).map((url, index) =>
                  <div key={url}><a href={url} target="_blank" rel="noreferrer" className={linkStyle}>Published rate source {index + 1}</a></div>)}
                {row.match_type !== 'rate' && row.gps_confirmed && <div>GPS point near the toll passage</div>}
                {row.match_time_difference_seconds != null && <div><dt className="inline font-medium">Time difference · </dt><dd className="inline">{row.match_time_difference_seconds} s</dd></div>}
                {row.match_reason && <div><dt className="inline font-medium">Reason · </dt><dd className="inline">{row.match_reason}</dd></div>}
              </dl>
            </details>
          </TableCell>
          <TableCell className="tabular-nums">{row.tag_no || '—'}</TableCell>
          <TableCell>{row.unit_id ? <Link href={runHref(id, `/units/${encodeURIComponent(row.unit_id)}`, scope)} className={linkStyle}>{row.unit_id}</Link> : '—'}</TableCell>
          <TableCell><InvoiceTrip row={row} id={id} scope={scope} /></TableCell>
          <TableCell><p>{row.agency || '—'}</p><p className="text-xs text-muted-foreground">{[row.entry_plaza, row.exit_plaza].filter((item) => item && item !== '-').join(' → ')}</p></TableCell>
          <TableCell><StatusBadge tone={matchTypes.find((option) => option.key === row.match_type)?.tone ?? (row.status === 'Matched' ? 'mint' : row.status === 'No GPS' ? 'neutral' : 'peach')}>{matchTypes.find((option) => option.key === row.match_type)?.label ?? row.status}</StatusBadge></TableCell>
          <TableCell>{money(row.billed_amount)}</TableCell><TableCell>{money(row.calculated_amount)}</TableCell><TableCell>{money(row.delta)}</TableCell>
        </TableRow>
      ))}</TableBody>
    </Table>
  );
}

function InvoiceTrip({ row, id, scope }: { row: Invoice; id: string; scope: DateScope }) {
  const trip = row.matched_trip_id || row.covering_trip_id;
  if (trip) {
    const evidence = row.matched_trip_id ? 'Linked toll passage' : 'Trip at toll time';
    const href = pathWithQuery(runHref(id, `/trips/${encodeURIComponent(trip)}`), {
      ...scope, evidence: row.matched_trip_id ? 'linked' : 'covering',
      toll_time: row.toll_timestamp, toll_event: row.matched_toll_event_id,
      toll_zone: invoiceTimeZone(row),
    });
    return <div>
      <Link href={href} className={linkStyle} aria-label={`View GPS for ${evidence.toLowerCase()}`}>View GPS</Link>
      <p className="text-xs text-muted-foreground">{evidence}</p>
    </div>;
  }
  if (row.trip_context_ambiguous && row.unit_id) {
    return <Link href={runHref(id, `/units/${encodeURIComponent(row.unit_id)}`, scope)} className={linkStyle}>Overlapping trips</Link>;
  }
  return <span className="text-muted-foreground">{row.toll_timestamp ? 'No trip at toll time' : 'Toll time unavailable'}</span>;
}

function Units({ id, scope }: { id: string; scope: DateScope }) {
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const result = useSWR<Page<Totals & { unit_id: string | null; trip_count: number }>>(pathWithQuery(fleetPath(id, 'units'), { ...scope, ...filters }), request, reconciliationRefresh);
  return <SectionCard className="gap-2 py-2" title="Unit breakdown" action={<SearchField label="Search units" placeholder="Search unit ID" value={search} onChange={setSearch} maxLength={128} />}>
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => data.items.length === 0 ? <EmptyState title="No units for this selection" /> : <>
        <Table>
          <TableHeader><TableRow>{['Unit', 'Trips', 'Invoices', 'Billed', 'Matched', 'Mismatches', 'Mismatch amount', 'No GPS'].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{data.items.map((row) => (
            <TableRow key={row.unit_id ?? 'unassigned'}>
              <TableCell>{row.unit_id ? <Link className={linkStyle} href={runHref(id, `/units/${encodeURIComponent(row.unit_id)}`, scope)}>{row.unit_id}</Link> : 'Unassigned'}</TableCell>
              <TableCell>{row.trip_count}</TableCell><TableCell>{row.invoice_count}</TableCell><TableCell>{money(row.billed)}</TableCell><TableCell>{row.matched}</TableCell>
              <TableCell>{row.mismatch_count}</TableCell><TableCell>{money(row.mismatch_amount)}</TableCell><TableCell>{row.no_gps}</TableCell>
            </TableRow>
          ))}</TableBody>
        </Table><Pager result={data} onChange={setPage} />
      </>}
    </DataState>
  </SectionCard>;
}

function QualityView({ id, scope }: { id: string; scope: DateScope }) {
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const result = useSWR<Quality>(pathWithQuery(fleetPath(id, 'quality'), { ...scope, ...filters }), request, reconciliationRefresh);
  return <SectionCard title="Data quality log" description={scope.from || scope.to ? 'Shows issues with a source date in this range. Clear dates to see issues without a source date.' : undefined}
    action={<SearchField label="Search data quality issues" placeholder="Issue, unit, or reason" value={search} onChange={setSearch} maxLength={128} />}>
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => data.items.length === 0 ? <EmptyState title="No quality issues recorded for this selection" /> : <>
        <ul className="mb-4 flex flex-wrap gap-2">{data.counts.map((item) => <li key={item.issue_type}><StatusBadge tone="neutral">{item.issue_type.replaceAll('_', ' ')} · {item.count}</StatusBadge></li>)}</ul>
        <Table>
          <TableHeader><TableRow>{['Issue', 'Unit', 'Reason', 'Disposition', 'Logged at'].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{data.items.map((row, i) => <TableRow key={`${row.record_id}-${i}`}>
            <TableCell>{row.issue_type.replaceAll('_', ' ')}</TableCell><TableCell>{row.unit_id ?? '—'}</TableCell>
            <TableCell className="min-w-48 whitespace-normal">{row.reason ?? '—'}</TableCell><TableCell>{row.disposition?.replaceAll('_', ' ') ?? '—'}</TableCell>
            <TableCell>{formatDateTime(row.processing_timestamp ?? null)}</TableCell>
          </TableRow>)}</TableBody>
        </Table><Pager result={data} onChange={setPage} />
      </>}
    </DataState>
  </SectionCard>;
}

function UnbilledView({ id, scope }: { id: string; scope: DateScope }) {
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const result = useSWR<Page<TollEvent>>(pathWithQuery(fleetPath(id, 'unbilled'), { ...scope, ...filters }), request, reconciliationRefresh);
  return <SectionCard className="gap-2 py-2" title="Unbilled toll events" action={<SearchField label="Search unbilled tolls" placeholder="Unit, plaza, agency, or trip" value={search} onChange={setSearch} maxLength={128} />}>
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => <><TollEventTable rows={data.items} id={id} scope={scope} linkTrips />{data.total > 0 && <Pager result={data} onChange={setPage} />}</>}
    </DataState>
  </SectionCard>;
}

export function TollEventTable({ rows, id, scope, linkTrips }: { rows: TollEvent[]; id: string; scope: DateScope; linkTrips?: boolean }) {
  if (!rows.length) return <EmptyState title="No toll events for this selection" />;
  return <Table>
    <TableHeader><TableRow>{['Local toll time', 'Unit', 'Plaza', 'Agency', 'Calculated', 'Method', ...(linkTrips ? ['Trip'] : [])].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
    <TableBody>{rows.map((row) => <TableRow key={row.event_id}>
      <TableCell>{formatTollDateTime(row.timestamp, tollEventTimeZone(row))}</TableCell><TableCell>{row.unit_id}</TableCell>
      <TableCell>{row.plaza_name || [row.raw?.start?.name, row.raw?.end?.name].filter(Boolean).join(' → ') || '—'}</TableCell><TableCell>{row.agency || row.raw?.tollAgencyAbbr?.join(', ') || '—'}</TableCell>
      <TableCell>{money(row.amount, row.currency)}</TableCell><TableCell>{row.payment_method?.replaceAll('_', ' ') ?? '—'}</TableCell>
      {linkTrips && <TableCell><Link className={linkStyle} href={runHref(id, `/trips/${encodeURIComponent(row.trip_id)}`, scope)}>View trip</Link></TableCell>}
    </TableRow>)}</TableBody>
  </Table>;
}
