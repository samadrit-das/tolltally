'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { AlertTriangle, ArrowUpRight, CircleDollarSign, Download, MapPinOff, Receipt, Tags } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, KpiCard, PageHeader, Pagination, SectionCard, SortableHead, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatCurrency, formatDateTime, formatInteger, formatPercent } from '@/lib/format';
import { pathWithQuery, request } from '@/services/http-api';
import { exportUrl, fleetPath, matchTypes, matchTypesHref, runHref, type Amount, type DateScope, type Invoice, type Page, type Quality, type Run, type Summary, type TollEvent, type Totals } from '@/services/tollmatch-api';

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
  const [page, setPage] = useState(1);
  const { data, error, mutate } = useSWR<Page<Run>>(`/tollmatch/fleets?page=${page}`, request, reconciliationRefresh);

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader title="TollMatch run history" description="Open a saved run to review its invoices, units, and GPS evidence."
        actions={<Link href="/tollmatch" className={linkStyle}>TollMatch overview</Link>} />
      <SectionCard title="Pipeline runs">
        <DataState data={data} error={error} onRetry={() => void mutate()}>
          {(result) => result.items.length === 0 ? <EmptyState title="No reconciliation runs" description="Runs will appear after the TollMatch pipeline saves them to MongoDB." /> : <>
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

function SummaryCards({ data }: { data: Summary }) {
  const totals = data.totals;
  const count = totals?.invoice_count ?? 0;
  const cards = [
    { label: 'Total toll spend', value: money(totals?.billed ?? 0), hint: `${formatInteger(count)} invoice lines`, icon: CircleDollarSign, tone: 'blue' as const },
    { label: 'Mismatches', value: formatInteger(totals?.mismatch_count ?? 0), icon: AlertTriangle, tone: 'peach' as const },
    { label: 'Mismatch amount', value: money(totals?.mismatch_amount ?? 0), hint: `Unassigned billed separately ${money(totals?.unassigned_amount ?? 0)}`, icon: Receipt, tone: 'pink' as const },
    { label: 'Top mismatch type', value: data.top_type ?? '—', icon: Tags, tone: 'lavender' as const },
    { label: 'Matched', value: count ? formatPercent((totals?.matched ?? 0) * 100 / count) : '—', hint: `${formatInteger(totals?.matched ?? 0)} invoice lines`, icon: Receipt, tone: 'mint' as const },
    { label: 'No GPS', value: formatInteger(totals?.no_gps ?? 0), icon: MapPinOff, tone: 'neutral' as const },
  ];
  return <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{cards.map((card) => <KpiCard key={card.label} {...card} wrapValue />)}</div>;
}

export function TollMatchRun({ id, initialScope, initialView }: { id: string; initialScope: DateScope; initialView?: string }) {
  const router = useRouter();
  const [draft, setDraft] = useState(initialScope);
  const [scope, setScope] = useState(initialScope);
  const [rangeError, setRangeError] = useState(false);
  const [view, setView] = useState<View>(views.find((item) => item.value === initialView)?.value ?? 'mismatches');
  const summary = useSWR<Summary>(pathWithQuery(fleetPath(id, 'summary'), scope), request, reconciliationRefresh);

  function change(next: DateScope, nextView: View) {
    setScope(next);
    setView(nextView);
    router.replace(runHref(id, '', next, nextView), { scroll: false });
  }

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <div className="flex flex-wrap gap-4">
        <Link href="/tollmatch/runs" className={linkStyle}>All TollMatch runs</Link>
        <Link href={matchTypesHref(id, scope)} className={linkStyle}>Match types by unit</Link>
      </div>
      <PageHeader title="Reconciliation overview" description={id} actions={<a href={exportUrl(id, scope)} className="inline-flex items-center gap-2 rounded-md border px-3 py-2 text-sm font-medium hover:bg-muted"><Download className="size-4" /> Export CSV</a>} />
      <form className="flex flex-wrap items-end gap-3 rounded-xl border bg-card p-4" onSubmit={(event) => {
        event.preventDefault();
        const invalid = Boolean(draft.from && draft.to && draft.from > draft.to);
        setRangeError(invalid);
        if (!invalid) change(draft, view);
      }}>
        <label className="grid gap-1 text-sm">From toll date (UTC)<Input type="date" value={draft.from ?? ''} onChange={(event) => setDraft({ ...draft, from: event.target.value })} /></label>
        <label className="grid gap-1 text-sm">Through toll date (UTC)<Input type="date" value={draft.to ?? ''} onChange={(event) => setDraft({ ...draft, to: event.target.value })} /></label>
        <Button type="submit">Apply dates</Button>
        <Button type="button" variant="outline" onClick={() => { setDraft({}); setRangeError(false); change({}, view); }}>Clear dates</Button>
        {rangeError && <p role="alert" className="w-full text-sm text-destructive">The From date must be on or before the Through date.</p>}
      </form>
      <DataState data={summary.data} error={summary.error} onRetry={() => void summary.mutate()}>
        {(data) => <>
          {data.run.status !== 'completed' && <p role="status" className="rounded-lg border bg-card p-3 text-sm">Run status: {data.run.stage ?? data.run.status ?? 'Unknown'}{data.run.error ? ` · ${data.run.error}` : ''}</p>}
          <SummaryCards data={data} />
          {data.statuses.length > 0 && <ul aria-label="Invoice status breakdown" className="flex flex-wrap gap-2">
            {data.statuses.map(({ status, count }) => <li key={status}><StatusBadge tone={status === 'Matched' ? 'mint' : status === 'No GPS' ? 'neutral' : 'peach'}>{status} · {formatInteger(count)}</StatusBadge></li>)}
          </ul>}
          <details className="rounded-lg border bg-card px-4 py-3 text-sm">
            <summary className="cursor-pointer font-medium">Run details</summary>
            <dl className="mt-3 grid gap-2 sm:grid-cols-2">
              <div><dt className="text-muted-foreground">Started</dt><dd>{formatDateTime(data.run.started_at ?? null)}</dd></div>
              <div><dt className="text-muted-foreground">Completed</dt><dd>{formatDateTime(data.run.completed_at ?? null)}</dd></div>
              <div><dt className="text-muted-foreground">Trips priced</dt><dd>{formatInteger(data.run.pricing_summary?.completed ?? null)}</dd></div>
              <div><dt className="text-muted-foreground">Incomplete pricing</dt><dd>{formatInteger(data.run.pricing_summary?.incomplete ?? null)}</dd></div>
              {Object.entries(data.run.inputs ?? {}).map(([key, value]) => <div key={key}><dt className="text-muted-foreground">{key.replaceAll('_', ' ')}</dt><dd className="break-all">{typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></div>)}
            </dl>
          </details>
        </>}
      </DataState>
      <nav aria-label="Reconciliation views" className="flex flex-wrap gap-2 border-b pb-3">
        {views.map((item) => <Button key={item.value} variant={view === item.value ? 'default' : 'outline'} aria-pressed={view === item.value} onClick={() => change(scope, item.value)}>{item.label}</Button>)}
      </nav>
      <RunSection key={JSON.stringify([view, scope.from, scope.to])} id={id} view={view} scope={scope} />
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
  const [page, setPage] = useState(1);
  const [matchType, setMatchType] = useState('');
  const [sort, setSort] = useState<Sort>('date');
  const [direction, setDirection] = useState<'asc' | 'desc'>('desc');
  const options = mismatches ? matchTypes.filter(({ key }) => mismatchTypes.has(key)) : matchTypes;
  const result = useSWR<Page<Invoice>>(pathWithQuery(fleetPath(id, mismatches ? 'mismatches' : 'reconciliation'), { ...scope, page, match_types: matchType, sort, direction }), request, reconciliationRefresh);
  return (
    <SectionCard title={mismatches ? 'Invoice mismatches' : 'All invoice comparisons'} action={
      <label className="flex items-center gap-2 text-sm">Match type
        <select className="rounded-md border bg-background px-2 py-1.5" value={matchType} onChange={(event) => {
          setMatchType(event.target.value);
          setPage(1);
        }}>
          <option value="">All</option>
          {options.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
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
      <TableHeader><TableRow>{header('date', 'Toll date')}<TableHead>Transaction</TableHead>{header('unit', 'Unit')}<TableHead>Trip</TableHead><TableHead>Agency / plaza</TableHead>{header('type', 'Status')}{header('amount', 'Billed')}<TableHead>Calculated</TableHead><TableHead>Delta</TableHead></TableRow></TableHeader>
      <TableBody>{rows.map((row) => (
        <TableRow key={row.record_id}>
          <TableCell>{formatDateTime(row.toll_timestamp)}</TableCell>
          <TableCell className="align-top">
            <details>
              <summary className="cursor-pointer font-medium">{row.transaction_id}</summary>
              <dl className="mt-2 max-w-60 space-y-1 whitespace-normal text-xs text-muted-foreground">
                <div><dt className="inline font-medium">Tag · </dt><dd className="inline">{row.tag_no || '—'}</dd></div>
                <div><dt className="inline font-medium">Posting date · </dt><dd className="inline">{formatDateTime(row.posting_date)}</dd></div>
                <div><dt className="inline font-medium">Matched plaza · </dt><dd className="inline">{row.matched_plaza || '—'}</dd></div>
                {row.match_type && <div><dt className="inline font-medium">Invoice billing method · </dt><dd className="inline">{row.invoice_payment_method === 'tag' ? 'Tag' : row.invoice_payment_method === 'plate' ? 'License plate' : 'Unknown'}</dd></div>}
                {row.tag_rate != null && <div><dt className="inline font-medium">Reference tag rate · </dt><dd className="inline">{money(row.tag_rate)}</dd></div>}
                {row.plate_rate != null && <div><dt className="inline font-medium">Reference plate rate · </dt><dd className="inline">{money(row.plate_rate)}</dd></div>}
                {row.match_type !== 'rate' && row.gps_confirmed && <div>GPS point near the toll passage</div>}
                {row.match_time_difference_seconds != null && <div><dt className="inline font-medium">Time difference · </dt><dd className="inline">{row.match_time_difference_seconds} s</dd></div>}
                {row.match_reason && <div><dt className="inline font-medium">Reason · </dt><dd className="inline">{row.match_reason}</dd></div>}
              </dl>
            </details>
          </TableCell>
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
  if (row.match_type === 'rate') {
    return <span className="text-muted-foreground">GPS preview is unavailable because only the rate was matched.</span>;
  }
  const trip = row.matched_trip_id || row.covering_trip_id;
  if (trip) {
    return <Link href={runHref(id, `/trips/${encodeURIComponent(trip)}`, scope)} className={linkStyle}>
      {row.matched_trip_id ? 'Linked trip' : 'Trip at toll time'}
    </Link>;
  }
  if (row.trip_context_ambiguous && row.unit_id) {
    return <Link href={runHref(id, `/units/${encodeURIComponent(row.unit_id)}`, scope)} className={linkStyle}>Overlapping trips</Link>;
  }
  return <span className="text-muted-foreground">{row.toll_timestamp ? 'No trip at toll time' : 'Toll time unavailable'}</span>;
}

function Units({ id, scope }: { id: string; scope: DateScope }) {
  const [page, setPage] = useState(1);
  const result = useSWR<Page<Totals & { unit_id: string | null; trip_count: number }>>(pathWithQuery(fleetPath(id, 'units'), { ...scope, page }), request, reconciliationRefresh);
  return <SectionCard title="Unit breakdown">
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => data.items.length === 0 ? <EmptyState title="No units with trips or invoices in this range" /> : <>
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
  const [page, setPage] = useState(1);
  const result = useSWR<Quality>(pathWithQuery(fleetPath(id, 'quality'), { ...scope, page }), request, reconciliationRefresh);
  return <SectionCard title="Data quality log" description={scope.from || scope.to ? 'Shows issues with a source date in this range. Clear dates to see issues without a source date.' : undefined}>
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
  const [page, setPage] = useState(1);
  const result = useSWR<Page<TollEvent>>(pathWithQuery(fleetPath(id, 'unbilled'), { ...scope, page }), request, reconciliationRefresh);
  return <SectionCard title="Unbilled toll events">
    <DataState data={result.data} error={result.error} onRetry={() => void result.mutate()}>
      {(data) => <><TollEventTable rows={data.items} id={id} scope={scope} linkTrips />{data.total > 0 && <Pager result={data} onChange={setPage} />}</>}
    </DataState>
  </SectionCard>;
}

export function TollEventTable({ rows, id, scope, linkTrips }: { rows: TollEvent[]; id: string; scope: DateScope; linkTrips?: boolean }) {
  if (!rows.length) return <EmptyState title="No toll events for this selection" />;
  return <Table>
    <TableHeader><TableRow>{['Time', 'Unit', 'Plaza', 'Agency', 'Calculated', 'Method', ...(linkTrips ? ['Trip'] : [])].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
    <TableBody>{rows.map((row) => <TableRow key={row.event_id}>
      <TableCell>{formatDateTime(row.timestamp)}</TableCell><TableCell>{row.unit_id}</TableCell>
      <TableCell>{row.plaza_name || [row.raw?.start?.name, row.raw?.end?.name].filter(Boolean).join(' → ') || '—'}</TableCell><TableCell>{row.agency || row.raw?.tollAgencyAbbr?.join(', ') || '—'}</TableCell>
      <TableCell>{money(row.amount, row.currency)}</TableCell><TableCell>{row.payment_method?.replaceAll('_', ' ') ?? '—'}</TableCell>
      {linkTrips && <TableCell><Link className={linkStyle} href={runHref(id, `/trips/${encodeURIComponent(row.trip_id)}`, scope)}>View trip</Link></TableCell>}
    </TableRow>)}</TableBody>
  </Table>;
}
