'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { ArrowRight, CheckCircle2, CircleDollarSign, FileClock, Layers3, Receipt, RotateCcw, Truck, TrendingUp, type LucideIcon } from 'lucide-react';
import { Area, AreaChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import useSWR from 'swr';
import { TollActivityMap } from '@/components/maps/toll-activity-map';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, SearchField, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Card, CardContent } from '@/components/ui/card';
import { ChartContainer, ChartLegend, ChartLegendContent, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { formatCompactCurrency, formatDateTime, formatInteger, formatPercent, formatShortDateKey } from '@/lib/format';
import { pathWithQuery, request } from '@/services/http-api';
import { defaultRun, fleetPath, matchTypes, matchTypesHref, overviewHref, runHref, runSelectorPath, tollsOverpaid, type DateScope, type Insights, type Page, type Plaza, type Run } from '@/services/tollmatch-api';
import { money } from './run-views';
import { TollDateForm } from './scope-form';
import { OverviewBreakdowns } from './overview-breakdowns';

const linkClass = 'inline-flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm font-medium text-link hover:bg-secondary focus-visible:outline-2 focus-visible:outline-offset-2';
const trendConfig = {
  billed: { label: 'Billed', color: '#3569b9' },
  expected: { label: 'Expected', color: '#278669' },
} satisfies ChartConfig;

export function TollMatchOverview({ selected, scope }: { selected?: string; scope: DateScope }) {
  const router = useRouter();
  const runs = useSWR<Page<Run>>(runSelectorPath, request);
  const id = selected || defaultRun(runs.data?.items)?.run_id;
  const selectedRun = runs.data?.items.find((run) => run.run_id === id);

  return (
    <div className="w-full space-y-3">
      <DataState data={runs.data} error={runs.error} onRetry={() => void runs.mutate()}>
        {(data) => <>
          <PageHeader compact title="TollMatch" actions={<>
            {id && <>
              <select aria-label="Reconciliation run" className={`${SELECT_CLASS} h-7 max-w-full py-0 text-xs`} value={id} onChange={(event) => router.replace(overviewHref(event.target.value, scope))}>
                {!selectedRun && <option value={id}>{id}</option>}
                {data.items.map((run) => <option key={run.run_id} value={run.run_id}>
                  {run.started_at ? formatDateTime(run.started_at) : run.run_id} · {run.status ?? run.stage ?? 'Saved'}
                </option>)}
              </select>
              <TollDateForm scope={scope} onChange={(next) => router.replace(overviewHref(id, next), { scroll: false })} />
            </>}
            <Link href="/tollmatch/runs" className="inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium hover:bg-muted"><FileClock aria-hidden className="size-3.5" /> Run history</Link>
          </>} />
          {id ? <RunOverview key={id} id={id} scope={scope} /> : <EmptyState title="No reconciliation runs yet" />}
        </>}
      </DataState>
    </div>
  );
}

function RunOverview({ id, scope }: { id: string; scope: DateScope }) {
  const [search, setSearch] = useState('');
  const metrics = useSWR<Insights>(pathWithQuery(fleetPath(id, 'insights'), scope), request);
  const plazas = useSWR<{ items: Plaza[] }>(pathWithQuery(fleetPath(id, 'plazas'), scope), request);

  return (
    <DataState data={metrics.data} error={metrics.error} onRetry={() => void metrics.mutate()}>
      {(data) => {
        const totals = data.totals;
        const invoices = totals?.invoice_count ?? 0;
        const expected = totals?.priced_count ? totals.expected : null;
        const hasDailyComparisons = data.trend.some((point) => point.priced_count > 0);
        const showTrend = hasDailyComparisons || data.trend.some((point) => point.billed_total != null);
        const matchRate = invoices ? data.matched_count / invoices * 100 : 0;
        const breakdown = new Map(data.types.map((item) => [item.type, item]));
        const query = search.trim().toLowerCase();
        const visibleTypes = matchTypes.filter(({ key, label }) => label.toLowerCase().includes(query) || key.includes(query));
        return <>
          <div aria-label="TollMatch headline figures" className="grid auto-cols-fr grid-flow-col gap-2 overflow-x-auto px-px py-1">
            <OverviewMetric label="Units with invoices" value={formatInteger(data.vehicle_count)} icon={Truck} tone="blue" />
            <OverviewMetric label="Tolls billed" value={money(totals?.billed ?? 0)} hint={`${formatInteger(invoices)} invoice lines`} icon={Receipt} tone="lavender" />
            <OverviewMetric label="Expected tolls" value={money(expected)} hint={expected == null ? 'No saved comparison rates' : `${formatInteger(totals?.priced_count ?? 0)} priced comparisons`} icon={CircleDollarSign} tone="mint" />
            <OverviewMetric label="Tolls overpaid" value={money(tollsOverpaid(totals))} hint={expected == null ? 'Expected tolls unavailable' : 'Billed minus expected'} icon={TrendingUp} tone="peach" />
            <OverviewMetric label="Invoice credits" value={money(totals?.refunds ?? 0)} hint="Negative billed lines" icon={RotateCcw} tone="mint" />
          </div>

          <div className="grid gap-5 xl:grid-cols-5">
            <SectionCard className="xl:col-span-3" title={hasDailyComparisons ? 'Billed vs. expected' : 'Tolls billed over time'}
              description={hasDailyComparisons ? 'Daily totals for invoice lines with comparable rates' : undefined}>
              {showTrend ? <CostTrend trend={data.trend} compare={hasDailyComparisons} /> : <EmptyState title={data.trend.length ? 'No daily comparison rates available' : 'No dated invoices in this period'} />}
            </SectionCard>
            <SectionCard className="xl:col-span-2" title="Toll locations" description="Up to 120 plazas linked to invoice lines. Larger markers represent more lines.">
              <DataState data={plazas.data} error={plazas.error} onRetry={() => void plazas.mutate()} rows={4}>
                {({ items }) => items.length ? <TollActivityMap countLabel="invoice lines" facilities={items.map((plaza, index) => ({
                  facilityId: String(index), name: plaza.name, road: plaza.agency,
                  lat: plaza.lat, lng: plaza.lng, tollCount: plaza.count, tollExpense: 0,
                }))} /> : <EmptyState title="No mapped plazas in this period" />}
              </DataState>
            </SectionCard>
          </div>

          <OverviewBreakdowns data={data} id={id} scope={scope} />

          <div className="grid gap-5 xl:grid-cols-5">
            <SectionCard className="xl:col-span-2" title="Invoice overview" action={<CheckCircle2 aria-hidden className="size-5 text-soft-mint-foreground" />}>
              <p className="text-3xl font-semibold tracking-tight">{invoices ? formatPercent(matchRate) : '—'}</p>
              <p className="mt-1 text-sm text-muted-foreground">Verified rate matches</p>
              <div className="my-4 h-2.5 overflow-hidden rounded-full bg-soft-yellow" aria-hidden>
                <div className="h-full rounded-full bg-soft-mint-foreground" style={{ width: `${matchRate}%` }} />
              </div>
              <dl className="space-y-2 text-sm">
                <div className="flex justify-between gap-2"><dt>Invoices linked to a toll event</dt><dd className="tabular-nums">{formatInteger(data.linked_count ?? 0)}</dd></div>
                <div className="flex justify-between gap-2"><dt>Verified rate matches</dt><dd className="tabular-nums">{formatInteger(data.matched_count)}</dd></div>
                <div className="flex justify-between gap-2 border-t pt-2 font-semibold"><dt>Total invoices</dt><dd className="tabular-nums">{formatInteger(invoices)}</dd></div>
              </dl>
              <Link href={runHref(id, '', scope, 'reconciliation')} className="mt-4 inline-flex items-center gap-2 text-sm font-medium text-link hover:underline">
                All invoices <ArrowRight aria-hidden className="size-4" />
              </Link>
            </SectionCard>
            <SectionCard className="xl:col-span-3" title="Match types" description="Invoice count and total billed by match type" action={
              <div className="flex flex-wrap items-center justify-end gap-2">
                <div className="w-40"><SearchField label="Search match types" placeholder="Search match types" value={search} onChange={setSearch} /></div>
                <Link href={matchTypesHref(id, scope)} className={linkClass}><Layers3 aria-hidden className="size-4" /> Group by unit</Link>
              </div>
            }>
              {visibleTypes.length ? <ul className="grid gap-2 sm:grid-cols-2">
                {visibleTypes.map(({ key, label, tone }) => (
                  <li key={key}><Link href={matchTypesHref(id, scope, [key])} className="flex h-full flex-wrap items-center justify-between gap-x-2 gap-y-1 rounded-lg border px-3 py-2 hover:bg-secondary focus-visible:outline-2">
                    <StatusBadge tone={tone}>{label}</StatusBadge>
                    <span className="flex gap-2 text-xs tabular-nums">
                      <span className="text-muted-foreground">{formatInteger(breakdown.get(key)?.count ?? 0)} lines</span>
                      <span className="font-semibold">{money(breakdown.has(key) ? breakdown.get(key)?.billed : 0)}</span>
                    </span>
                  </Link></li>
                ))}
              </ul> : <EmptyState title="No match types found" />}
            </SectionCard>
          </div>
        </>;
      }}
    </DataState>
  );
}

function OverviewMetric({ label, value, hint, icon: Icon, tone }: {
  label: string; value: string; hint?: string; icon: LucideIcon; tone: Tone;
}) {
  return <Card size="sm" className="surface-card min-w-36 border-border py-2">
    <CardContent className="space-y-0.5">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-medium text-muted-foreground">{label}</p>
        <StatusBadge tone={tone}><Icon aria-hidden className="size-3" /></StatusBadge>
      </div>
      <p className="break-words text-lg font-semibold tracking-tight tabular-nums">{value}</p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </CardContent>
  </Card>;
}

function CostTrend({ trend, compare }: { trend: Insights['trend']; compare: boolean }) {
  const points = trend.map((point) => {
    const billed = compare ? (point.priced_count > 0 ? point.billed : null) : point.billed_total;
    return {
      date: point.date, billed: billed == null ? null : Number(billed),
      expected: point.priced_count > 0 && point.expected != null ? Number(point.expected) : null,
    };
  });
  return <ChartContainer config={trendConfig} className="h-72 w-full">
    <AreaChart data={points} margin={{ left: 4, right: 8, top: 8 }}>
      <CartesianGrid vertical={false} />
      <XAxis dataKey="date" tickFormatter={formatShortDateKey} minTickGap={24} tickLine={false} />
      <YAxis tickFormatter={(value) => formatCompactCurrency(value)} width={60} tickLine={false} />
      <ChartTooltip content={<ChartTooltipContent labelFormatter={(value) => formatShortDateKey(String(value))}
        formatter={(value, name) => <span>{trendConfig[name as keyof typeof trendConfig]?.label} · {money(Number(value))}</span>} />} />
      <ChartLegend content={<ChartLegendContent />} />
      <Area dataKey="billed" type="monotone" stroke="var(--color-billed)" fill="var(--color-billed)" fillOpacity={0.13} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
      {compare && <Area dataKey="expected" type="monotone" stroke="var(--color-expected)" fill="var(--color-expected)" fillOpacity={0.07} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />}
    </AreaChart>
  </ChartContainer>;
}
