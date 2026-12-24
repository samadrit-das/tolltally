'use client';

import { ClipboardCheck, FileClock, FileSearch, Layers3, LayoutDashboard, Receipt, Truck } from 'lucide-react';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense } from 'react';
import useSWR from 'swr';
import { request } from '@/services/http-api';
import {
  defaultRun, matchTypes, matchTypesHref, overviewHref, runHref, runSelectorPath, type Page, type Run,
} from '@/services/tollmatch-api';
import { SidebarNav, type SidebarItem } from './sidebar-nav';

type Props = { pathname: string; onNavigate?: () => void };

export function TollMatchSidebar(props: Props) {
  return (
    <Suspense fallback={<SidebarNav tollMatch items={workspaceLinks(props.pathname)} onNavigate={props.onNavigate} />}>
      <RunNavigation {...props} />
    </Suspense>
  );
}

function workspaceLinks(pathname: string, overview = '/tollmatch'): SidebarItem[] {
  return [
    { href: overview, label: 'Overview', icon: LayoutDashboard, active: pathname === '/tollmatch' },
    { href: '/tollmatch/runs', label: 'Run history', icon: FileClock, active: pathname === '/tollmatch/runs' },
  ];
}

function RunNavigation({ pathname, onNavigate }: Props) {
  const { runId } = useParams<{ runId?: string }>();
  const query = useSearchParams();
  const selectedRun = runId || query.get('run');
  const runs = useSWR<Page<Run>>(selectedRun ? null : runSelectorPath, request);
  const id = selectedRun || defaultRun(runs.data?.items)?.run_id;
  const scope = { from: query.get('from') || undefined, to: query.get('to') || undefined };
  const items = workspaceLinks(pathname, selectedRun ? overviewHref(selectedRun, scope) : overviewHref(undefined, scope));

  if (id) {
    const subpage = pathname.split('/')[3];
    const view = runId && !subpage ? query.get('view') || 'mismatches' : '';
    const onMatchTypes = subpage === 'match-types';
    const selected = new Set(onMatchTypes ? query.get('match_types')?.split(',') : []);
    items.splice(1, 0,
      { href: matchTypesHref(id, scope, matchTypes.filter(({ key }) => selected.has(key)).map(({ key }) => key)),
        label: 'Match types', icon: Layers3, active: onMatchTypes },
      { href: runHref(id, '', scope, 'reconciliation'), label: 'Invoices', icon: Receipt,
        active: view === 'mismatches' || view === 'reconciliation' || subpage === 'trips' },
      { href: runHref(id, '', scope, 'units'), label: 'Units', icon: Truck, active: view === 'units' || subpage === 'units' },
      { href: runHref(id, '', scope, 'quality'), label: 'Data quality', icon: ClipboardCheck, active: view === 'quality' },
      { href: runHref(id, '', scope, 'unbilled'), label: 'Unbilled tolls', icon: FileSearch, active: view === 'unbilled' },
    );
  }

  return <SidebarNav tollMatch items={items} onNavigate={onNavigate} />;
}
