import type { Metadata } from 'next';
import { TollMatchOverview } from '@/components/tollmatch/overview';

export const metadata: Metadata = { title: { absolute: 'TollMatch' } };

export default async function TollMatchPage({
  searchParams,
}: { searchParams: Promise<{ run?: string; from?: string; to?: string }> }) {
  const { run, from, to } = await searchParams;
  return <TollMatchOverview selected={run} scope={{ from, to }} />;
}
