import { TollMatchRun } from '@/components/tollmatch/run-views';

export default async function RunPage({
  params,
  searchParams,
}: {
  params: Promise<{ runId: string }>;
  searchParams: Promise<{ from?: string; to?: string; view?: string }>;
}) {
  const [{ runId }, { from, to, view }] = await Promise.all([params, searchParams]);
  return <TollMatchRun id={runId} initialScope={{ from, to }} initialView={view} />;
}
