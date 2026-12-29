'use client';

import Link from 'next/link';
import { useState } from 'react';
import { ArrowRight, Download } from 'lucide-react';
import { Pie, PieChart } from 'recharts';
import { EmptyState, SectionCard, SortableHead } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { ChartContainer, ChartTooltip, ChartTooltipContent } from '@/components/ui/chart';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { csvBlob, downloadBlob } from '@/lib/csv';
import { formatInteger, formatPercent } from '@/lib/format';
import { runHref, tollsOverpaid, type DateScope, type Insights } from '@/services/tollmatch-api';
import { linkStyle, money } from './run-views';

const unitColumns = [
  { key: 'billed', label: 'Tolls billed' },
  { key: 'mismatch_amount', label: 'Mismatch amount' },
] as const;

type Slice = { key: string; label: string; amount: number; fill: string; detail?: string };

function TollPie({ slices }: { slices: Slice[] }) {
  const total = slices.reduce((sum, slice) => sum + slice.amount, 0);
  return <div className="grid items-center gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
    <ul className="max-h-56 space-y-2 overflow-auto text-sm">
      {slices.map((slice) => <li key={slice.key} className="flex gap-2">
        <span aria-hidden className="mt-1.5 size-2.5 shrink-0 rounded-sm" style={{ backgroundColor: slice.fill }} />
        <div className="min-w-0">
          <p className="break-words font-medium">{slice.label}</p>
          <p className="text-xs tabular-nums text-muted-foreground">{money(slice.amount)} · {formatPercent(slice.amount / total * 100)}</p>
          {slice.detail && <p className="text-xs text-muted-foreground">{slice.detail}</p>}
        </div>
      </li>)}
    </ul>
    <ChartContainer config={{ amount: { label: 'Amount' } }} className="h-56 w-full">
      <PieChart>
        <ChartTooltip content={<ChartTooltipContent hideLabel nameKey="label" formatter={(value, _name, item) =>
          <span>{item.payload.label} · {money(Number(value))}</span>} />} />
        <Pie data={slices} dataKey="amount" nameKey="label" outerRadius="90%" stroke="var(--card)" strokeWidth={2} isAnimationActive={false} />
      </PieChart>
    </ChartContainer>
  </div>;
}

export function OverviewBreakdowns({ data, id, scope }: { data: Insights; id: string; scope: DateScope }) {
  const totals = data.totals;
  const above = totals?.above_expected_count;
  const overpaid = tollsOverpaid(totals);
  const expected = totals?.priced_count && totals.expected != null ? Number(totals.expected) : 0;
  const invoiceSlices: Slice[] = [
    { key: 'expected', label: 'Expected tolls', amount: expected, fill: '#386cb9',
      detail: above == null ? undefined : `${formatInteger((totals?.priced_count ?? 0) - above)} priced lines at or below expected` },
    { key: 'overpaid', label: 'Tolls overpaid', amount: overpaid ?? 0, fill: '#d36f24',
      detail: above == null ? undefined : `${formatInteger(above)} priced lines above expected` },
  ].filter((slice) => slice.amount > 0);

  const [sort, setSort] = useState<{ key: (typeof unitColumns)[number]['key']; direction: 'asc' | 'desc' }>({ key: 'mismatch_amount', direction: 'desc' });
  const units = [...(data.top_units ?? [])].sort((a, b) => {
    const difference = Number(a[sort.key]) - Number(b[sort.key]);
    return sort.direction === 'asc' ? difference : -difference;
  });

  return <div className="grid gap-3 xl:grid-cols-2">
    <SectionCard title="Tolls breakdown by invoice status" action={
      <Link href={runHref(id, '', scope, 'reconciliation')} className={`text-sm ${linkStyle}`}>View invoices</Link>
    }>
      {invoiceSlices.length ? <TollPie slices={invoiceSlices} /> : <EmptyState title="No positive toll amounts to chart" description="This chart uses the saved expected tolls and the billed-minus-expected total." />}
    </SectionCard>
    <SectionCard className="min-w-0" title="Top units by mismatch" action={units.length > 0 && <Button size="sm" variant="outline" onClick={() => {
      const rows = units.map(({ unit_id, billed, mismatch_amount }) => [
        /^[\s]*[=+\-@\t\r]/.test(unit_id) ? `'${unit_id}` : unit_id, billed, mismatch_amount,
      ]);
      downloadBlob(csvBlob(['Unit', 'Tolls billed', 'Mismatch amount'], rows), 'tollmatch-top-unit-mismatches.csv');
    }}><Download aria-hidden /> Export CSV</Button>}>
      {units.length ? <>
        <div className="[&>[data-slot=table-container]]:max-h-56 [&>[data-slot=table-container]]:overflow-y-auto">
          <Table>
            <TableHeader className="sticky top-0 z-10 bg-card"><TableRow>
              <TableHead>Unit</TableHead>
              {unitColumns.map(({ key, label }) => <SortableHead key={key} label={label} className="text-right"
                active={sort.key === key} direction={sort.direction} onSort={() => setSort({
                  key, direction: sort.key === key && sort.direction === 'desc' ? 'asc' : 'desc',
                })} />)}
            </TableRow></TableHeader>
            <TableBody>{units.map((unit) => <TableRow key={unit.unit_id}>
              <TableCell><Link href={runHref(id, `/units/${encodeURIComponent(unit.unit_id)}`, scope)} className={linkStyle}>{unit.unit_id}</Link></TableCell>
              <TableCell className="text-right tabular-nums">{money(unit.billed)}</TableCell>
              <TableCell className="text-right tabular-nums">{money(unit.mismatch_amount)}</TableCell>
            </TableRow>)}</TableBody>
          </Table>
        </div>
        <Link href={runHref(id, '', scope, 'units')} className={`mt-3 inline-flex items-center gap-1.5 text-sm ${linkStyle}`}>All units <ArrowRight aria-hidden className="size-4" /></Link>
      </> : <EmptyState title="No unit mismatches for this selection" />}
    </SectionCard>
  </div>;
}
