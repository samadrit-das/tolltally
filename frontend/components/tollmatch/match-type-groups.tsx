'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ChevronDown, ChevronUp, Filter } from 'lucide-react';
import { Fragment, useState } from 'react';
import useSWR from 'swr';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, Pagination, SearchField, SectionCard, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatInteger } from '@/lib/format';
import { pathWithQuery, request } from '@/services/http-api';
import {
  fleetPath, matchTypes, matchTypesHref, runHref, tollsOverpaid,
  type DateScope, type Invoice, type MatchType, type Page, type UnitMatchGroup,
} from '@/services/tollmatch-api';
import { InvoiceTable, linkStyle, money } from './run-views';
import { TollDateForm } from './scope-form';
import { usePagedSearch } from './use-paged-search';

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
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const [expanded, setExpanded] = useState<string>();
  const groups = useSWR<Page<UnitMatchGroup>>(pathWithQuery(fleetPath(id, 'match-types'), {
    ...scope, ...filters, match_types: selected.join(','), limit: groupSize,
  }), request);

  function change(nextScope: DateScope, nextTypes: MatchType[]) {
    setScope(nextScope);
    setSelected(nextTypes);
    setPage(1);
    setExpanded(undefined);
    router.replace(matchTypesHref(id, nextScope, nextTypes), { scroll: false });
  }

  return (
    <div className="mx-auto max-w-7xl space-y-3">
      <PageHeader compact title="Match types by unit" actions={<>
        <SearchField label="Search unit ID" placeholder="Search unit ID" value={search} maxLength={128} onChange={(value) => {
          setSearch(value);
          setExpanded(undefined);
        }} />
        <Popover>
          <PopoverTrigger render={<Button variant="outline" size="sm" />}>
            <Filter aria-hidden /> {selected.length ? `Match types (${selected.length})` : 'Match types'}
          </PopoverTrigger>
          <PopoverContent align="end">
            <fieldset className="grid max-h-[45vh] gap-1 overflow-y-auto px-1">
              <legend className="sr-only">Match types</legend>
              {matchTypes.map(({ key, label }) => <label key={key} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 hover:bg-muted">
                <input type="checkbox" checked={selected.includes(key)} onChange={(event) =>
                  change(scope, event.target.checked ? [...selected, key] : selected.filter((type) => type !== key))} />
                {label}
              </label>)}
            </fieldset>
            <Button variant="ghost" size="sm" onClick={() => change(scope, [])} disabled={!selected.length}>Clear match types</Button>
            <details className="px-2 text-xs text-muted-foreground">
              <summary className="cursor-pointer">How match types are assigned</summary>
              <p className="mt-2">Rate Match means the billed amount agrees with the reference rate. GPS+Rate Match also confirms the truck was near the billed plaza at the transaction time.</p>
            </details>
          </PopoverContent>
        </Popover>
        <TollDateForm scope={scope} onChange={(dates) => change(dates, selected)} />
      </>} />

      <SectionCard className="gap-2 py-2" title="Unit groups">
        <DataState data={groups.data} error={groups.error} onRetry={() => void groups.mutate()}>
          {(data) => data.items.length ? <>
            <Table>
              <TableHeader><TableRow>{['Match type', 'Unit', 'Invoices', 'Billed', 'Expected', 'Tolls overpaid', 'Invoice detail'].map((label) => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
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
                    <TableCell className="tabular-nums">{money(tollsOverpaid(group))}</TableCell>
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
  const { search, setSearch, filters, setPage } = usePagedSearch();
  const invoices = useSWR<Page<Invoice>>(pathWithQuery(fleetPath(id, 'reconciliation'), {
    ...scope, match_types: group.type, unit: group.unit_id, unassigned: group.unit_id === null,
    ...filters, limit: invoiceSize,
  }), request);
  return <div className="space-y-2">
    <SearchField label="Search invoices in this group" placeholder="Transaction, tag, or plaza" value={search} onChange={setSearch} maxLength={128} />
    <DataState data={invoices.data} error={invoices.error} onRetry={() => void invoices.mutate()}>
      {(data) => <>
        <InvoiceTable rows={data.items} id={id} scope={scope} />
        {data.total > 0 && <Pagination page={data.page} total={data.total} pageCount={Math.max(1, Math.ceil(data.total / data.limit))} onPageChange={setPage} />}
      </>}
    </DataState>
  </div>;
}
