'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowRight, CheckCircle2, CircleDollarSign, FileClock, Layers3, Receipt, RotateCcw, Truck, TrendingUp, type LucideIcon } from 'lucide-react';
import { Area, AreaChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import useSWR from 'swr';
import { TollActivityMap } from '@/components/maps/toll-activity-map';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, SectionCard, StatusBadge, type Tone } from '@/components/shared/ui-kit';
import { Card, CardContent } from '@/components/ui/card';
import { ChartContainer, ChartLegend, ChartLegendContent, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { formatCompactCurrency, formatDateTime, formatInteger, formatPercent, formatShortDateKey } from '@/lib/format';
import { pathWithQuery, request } from '@/services/http-api';
import { defaultRun, fleetPath, matchTypes, matchTypesHref, overviewHref, runHref, runSelectorPath, type DateScope, type Insights, type Page, type Plaza, type Run } from '@/services/tollmatch-api';
import { money } from './run-views';
import { TollDateForm } from './scope-form';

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
    <div className="mx-auto max-w-7xl space-y-5">
      <PageHeader title="TollMatch" description="Review billed tolls, compare expected charges, and investigate results by unit."
        actions={<Link href="/tollmatch/runs" className={linkClass}><FileClock aria-hidden className="size-4" /> Run history</Link>} />
      <DataState data={runs.data} error={runs.error} onRetry={() => void runs.mutate()}>
        {(data) => id ? <>
          <section aria-label="Reporting filters" className="flex flex-wrap items-end justify-between gap-4 rounded-xl border bg-card p-4">
            <label className="grid w-full max-w-sm gap-1 text-xs font-medium">
              Reconciliation run
              <select className={SELECT_CLASS} value={id} onChange={(event) => router.replace(overviewHref(event.target.value))}>
                {!selectedRun && <option value={id}>{id}</option>}
                {data.items.map((run) => <option key={run.run_id} value={run.run_id}>
                  {run.started_at ? formatDateTime(run.started_at) : run.run_id} · {run.status ?? run.stage ?? 'Saved'}
                </option>)}
              </select>
            </label>
            <TollDateForm key={JSON.stringify([id, scope])} scope={scope} onChange={(next) => router.replace(overviewHref(id, next), { scroll: false })} />
          </section>
          <RunOverview key={id} id={id} scope={scope} />
        </> : <EmptyState title="No reconciliation runs yet" description="Saved TollMatch runs will appear here." />}
      </DataState>
    </div>
  );
}

function RunOverview({ id, scope }: { id: string; scope: DateScope }) {
  const metrics = useSWR<Insights>(pathWithQuery(fleetPath(id, 'insights'), scope), request);
  const plazas = useSWR<{ items: Plaza[] }>(pathWithQuery(fleetPath(id, 'plazas'), scope), request);

  return (
    <DataState data={metrics.data} error={metrics.error} onRetry={() => void metrics.mutate()}>
      {(data) => {
        const totals = data.totals;
        const invoices = totals?.invoice_count ?? 0;
        const matchRate = invoices ? data.matched_count / invoices * 100 : 0;
        const counts = new Map(data.types.map(({ type, count }) => [type, count]));
        return <>
          <div aria-label="TollMatch headline figures" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <OverviewMetric label="Units with invoices" value={formatInteger(data.vehicle_count)} icon={Truck} tone="blue" />
            <OverviewMetric label="Tolls billed" value={money(totals?.billed ?? 0)} hint={`${formatInteger(invoices)} invoice lines`} icon={Receipt} tone="lavender" />
            <OverviewMetric label="Expected tolls" value={money(totals?.priced_count ? totals.expected : null)} hint={`${formatInteger(totals?.priced_count ?? 0)} priced comparisons`} icon={CircleDollarSign} tone="mint" />
            <OverviewMetric label="Positive rate differences" value={money(totals?.overpaid ?? 0)} hint="Sum of differences where billed exceeded expected" icon={TrendingUp} tone="peach" />
            <OverviewMetric label="Invoice credits" value={money(totals?.refunds ?? 0)} hint="Negative billed lines" icon={RotateCcw} tone="mint" />
          </div>

          <div className="grid gap-5 xl:grid-cols-5">
            <SectionCard className="xl:col-span-3" title="Billed vs. expected" description="Daily totals for invoice lines with comparable rates">
              {data.trend.length ? <CostTrend trend={data.trend} /> : <EmptyState title="No dated invoices in this period" />}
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
            <SectionCard className="xl:col-span-3" title="Match types" action={
              <Link href={matchTypesHref(id, scope)} className={linkClass}><Layers3 aria-hidden className="size-4" /> Group by unit</Link>
            }>
              <ul className="grid gap-2 sm:grid-cols-2">
                {matchTypes.map(({ key, label, tone }) => (
                  <li key={key}><Link href={matchTypesHref(id, scope, [key])} className="flex items-center justify-between gap-2 rounded-lg border px-3 py-2 hover:bg-secondary focus-visible:outline-2">
                    <StatusBadge tone={tone}>{label}</StatusBadge>
                    <span className="text-sm font-semibold tabular-nums">{formatInteger(counts.get(key) ?? 0)}</span>
                  </Link></li>
                ))}
              </ul>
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
  return <Card className="surface-card border-border py-4">
    <CardContent className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium text-muted-foreground">{label}</p>
        <StatusBadge tone={tone}><Icon aria-hidden className="size-4" /></StatusBadge>
      </div>
      <p className="break-words text-2xl font-semibold tracking-tight tabular-nums">{value}</p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </CardContent>
  </Card>;
}

function CostTrend({ trend }: { trend: Insights['trend'] }) {
  const points = trend.map((point) => ({
    date: point.date, billed: point.priced_count > 0 ? Number(point.billed) : null,
    expected: point.priced_count > 0 ? Number(point.expected) : null,
  }));
  return <ChartContainer config={trendConfig} className="h-72 w-full">
    <AreaChart data={points} margin={{ left: 4, right: 8, top: 8 }}>
      <CartesianGrid vertical={false} />
      <XAxis dataKey="date" tickFormatter={formatShortDateKey} minTickGap={24} tickLine={false} />
      <YAxis tickFormatter={(value) => formatCompactCurrency(value)} width={60} tickLine={false} />
      <ChartTooltip content={<ChartTooltipContent labelFormatter={(value) => formatShortDateKey(String(value))}
        formatter={(value, name) => <span>{trendConfig[name as keyof typeof trendConfig]?.label} · {money(Number(value))}</span>} />} />
      <ChartLegend content={<ChartLegendContent />} />
      <Area dataKey="billed" type="monotone" stroke="var(--color-billed)" fill="var(--color-billed)" fillOpacity={0.13} strokeWidth={2} isAnimationActive={false} />
      <Area dataKey="expected" type="monotone" stroke="var(--color-expected)" fill="var(--color-expected)" fillOpacity={0.07} strokeWidth={2} isAnimationActive={false} />
    </AreaChart>
  </ChartContainer>;
}
