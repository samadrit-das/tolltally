'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowLeft, ChevronDown, ChevronUp, Filter } from 'lucide-react';
import { Fragment, useState } from 'react';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, Pagination, SearchField, SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatInteger } from '@/lib/format';
import { pathWithQuery, request } from '@/services/http-api';
import {
  fleetPath, matchTypes, matchTypesHref, overviewHref, runHref,
  type DateScope, type Insights, type Invoice, type MatchType, type Page, type UnitMatchGroup,
} from '@/services/tollmatch-api';
import { InvoiceTable, linkStyle, money } from './run-views';
import { TollDateForm } from './scope-form';

const groupSize = 24;
const invoiceSize = 12;
const category = new Map(matchTypes.map((type) => [type.key, type]));

export function MatchTypeGroups({ id, initialScope, initialTypes }: {
  id: string;
  initialScope: DateScope;
  initialTypes: MatchType[];
}) {
  const router = useRouter();
  const [scope, setScope] = useState(initialScope);
  const [selected, setSelected] = useState(initialTypes);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<string>();
  const overview = useSWR<Insights>(pathWithQuery(fleetPath(id, 'insights'), scope), request);
  const groups = useSWR<Page<UnitMatchGroup>>(pathWithQuery(fleetPath(id, 'match-types'), {
    ...scope, match_types: selected.join(','), search: search.trim(), page, limit: groupSize,
  }), request);
  const counts = new Map(overview.data?.types.map(({ type, count }) => [type, count]));

  function change(nextScope: DateScope, nextTypes: MatchType[]) {
    setScope(nextScope);
    setSelected(nextTypes);
    setPage(1);
    setExpanded(undefined);
    router.replace(matchTypesHref(id, nextScope, nextTypes), { scroll: false });
  }

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <Link className={`inline-flex items-center gap-2 text-sm ${linkStyle}`} href={overviewHref(id, scope)}>
        <ArrowLeft aria-hidden className="size-4" /> TollMatch overview
      </Link>
      <PageHeader title="Match types by unit" description="Choose one or more match types, then open a unit’s invoices to review the evidence."
        actions={<Link className={linkStyle} href={runHref(id, '', scope, 'units')}>All fleet units</Link>} />

      <SectionCard title="Filter match types" action={
        <Button variant="ghost" size="sm" onClick={() => change(scope, [])} disabled={!selected.length}>
          <Filter aria-hidden /> Clear match types
        </Button>
      }>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {matchTypes.map(({ key, label, tone }) => {
            const active = selected.includes(key);
            return <button key={key} type="button" aria-pressed={active}
              onClick={() => change(scope, active ? selected.filter((type) => type !== key) : [...selected, key])}
              className="flex items-center justify-between gap-2 rounded-lg border bg-card px-3 py-2.5 text-left text-sm hover:bg-secondary focus-visible:outline-2 aria-pressed:border-link aria-pressed:bg-soft-blue">
              <StatusBadge tone={tone}>{label}</StatusBadge>
              <span className="font-semibold tabular-nums">{overview.data ? formatInteger(counts.get(key) ?? 0) : '—'}</span>
            </button>;
          })}
        </div>
        <details className="mt-3 text-xs text-muted-foreground">
          <summary className="cursor-pointer font-medium text-link">How match types are assigned</summary>
          <p className="mt-2 max-w-3xl">Rate Match means the billed amount agrees with the reference rate. GPS+Rate Match also confirms the truck was near the billed plaza at the transaction time. Ambiguous passages need review. Specialized billing and policy statuses require verified evidence.</p>
        </details>
        <div className="mt-4 flex flex-wrap items-end justify-between gap-3 border-t pt-4">
          <TollDateForm key={JSON.stringify(scope)} scope={scope} onChange={(dates) => change(dates, selected)} />
          <SearchField label="Search unit ID" placeholder="Search unit ID" value={search} onChange={(value) => {
            setSearch(value);
            setPage(1);
            setExpanded(undefined);
          }} />
        </div>
      </SectionCard>

      <SectionCard title="Unit groups" description={selected.length ? `${selected.length} match ${selected.length === 1 ? 'type' : 'types'} selected` : 'All match types'}>
        <DataState data={groups.data} error={groups.error} onRetry={() => void groups.mutate()}>
          {(data) => data.items.length ? <>
            <Table>
              <TableHeader><TableRow>{['Match type', 'Unit', 'Invoices', 'Billed', 'Expected', 'Positive rate differences', 'Invoice detail'].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
              <TableBody>{data.items.map((group) => {
                const option = category.get(group.type);
                const key = JSON.stringify([group.type, group.unit_id]);
                return <Fragment key={key}>
                  <TableRow className={expanded === key ? 'bg-muted/40' : undefined}>
                    <TableCell><StatusBadge tone={option?.tone ?? 'neutral'}>{option?.label ?? group.type}</StatusBadge></TableCell>
                    <TableCell>{group.unit_id ? <>
                      <Link className={linkStyle} href={runHref(id, `/units/${encodeURIComponent(group.unit_id)}`, scope)}>{group.unit_name || group.unit_id}</Link>
                      {group.unit_name && group.unit_name !== group.unit_id ? <p className="text-xs text-muted-foreground">{group.unit_id}</p> : null}
                    </> : 'Unassigned unit'}</TableCell>
                    <TableCell className="tabular-nums">{formatInteger(group.invoice_count)}</TableCell>
                    <TableCell className="tabular-nums">{money(group.billed)}</TableCell>
                    <TableCell className="tabular-nums">{money(group.priced_count > 0 ? group.expected : null)}</TableCell>
                    <TableCell className="tabular-nums">{money(group.overpaid)}</TableCell>
                    <TableCell>
                      <Button size="sm" variant="ghost" aria-expanded={expanded === key} onClick={() => setExpanded(expanded === key ? undefined : key)}>
                        {expanded === key ? <ChevronUp aria-hidden /> : <ChevronDown aria-hidden />} Invoices
                      </Button>
                    </TableCell>
                  </TableRow>
                  {expanded === key && <TableRow><TableCell colSpan={7} className="bg-muted/30 p-3">
                    <GroupedInvoices id={id} scope={scope} group={group} />
                  </TableCell></TableRow>}
                </Fragment>;
              })}</TableBody>
            </Table>
            <Pagination page={data.page} total={data.total} pageCount={Math.max(1, Math.ceil(data.total / data.limit))} onPageChange={(next) => {
              setPage(next);
              setExpanded(undefined);
            }} />
          </> : <EmptyState title="No unit groups match these filters" description="Try another match type, unit ID, or date range." />}
        </DataState>
      </SectionCard>
    </div>
  );
}

function GroupedInvoices({ id, scope, group }: { id: string; scope: DateScope; group: UnitMatchGroup }) {
  const [page, setPage] = useState(1);
  const invoices = useSWR<Page<Invoice>>(pathWithQuery(fleetPath(id, 'reconciliation'), {
    ...scope, match_types: group.type, unit: group.unit_id, unassigned: group.unit_id === null,
    page, limit: invoiceSize,
  }), request);
  return <DataState data={invoices.data} error={invoices.error} onRetry={() => void invoices.mutate()}>
    {(data) => <>
      <InvoiceTable rows={data.items} id={id} scope={scope} />
      {data.total > 0 && <Pagination page={data.page} total={data.total} pageCount={Math.max(1, Math.ceil(data.total / data.limit))} onPageChange={setPage} />}
    </>}
  </DataState>;
}
