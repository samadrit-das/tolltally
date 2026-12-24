import type { Metadata } from 'next';
import { connection } from 'next/server';
import { DashboardView } from '@/components/dashboard/dashboard-view';
import { getFleetHeadlines } from '@/services/http-api';

export const metadata: Metadata = {
  title: 'Dashboard',
};

export default async function DashboardPage() {
  if (process.env.NEXT_PUBLIC_DATA_SOURCE === 'mock') return <DashboardView />;

  await connection();
  const initial = await getFleetHeadlines({}, {
    baseUrl: process.env.TOLLTALLY_INTERNAL_API_BASE_URL,
    signal: AbortSignal.timeout(2000),
  }).catch(() => undefined);
  return <DashboardView initial={initial} />;
}
