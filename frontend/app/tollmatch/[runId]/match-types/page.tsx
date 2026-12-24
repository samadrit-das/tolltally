import type { Metadata } from 'next';
import { MatchTypeGroups } from '@/components/tollmatch/match-type-groups';
import { matchTypes } from '@/services/tollmatch-api';

export const metadata: Metadata = { title: 'TollMatch by match type' };

export default async function MatchTypesPage({
  params,
  searchParams,
}: {
  params: Promise<{ runId: string }>;
  searchParams: Promise<{ from?: string; to?: string; match_types?: string }>;
}) {
  const [{ runId }, { from, to, match_types }] = await Promise.all([params, searchParams]);
  const requested = new Set(typeof match_types === 'string' ? match_types.split(',') : []);
  const selected = matchTypes.filter(({ key }) => requested.has(key)).map(({ key }) => key);
  return <MatchTypeGroups key={runId} id={runId} initialScope={{ from, to }} initialTypes={selected} />;
}
