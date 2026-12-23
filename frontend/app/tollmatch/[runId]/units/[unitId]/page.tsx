import { TollMatchUnit } from '@/components/tollmatch/evidence-views';
import type { DateScope } from '@/services/tollmatch-api';

export default async function UnitPage({
  params,
  searchParams,
}: {
  params: Promise<{ runId: string; unitId: string }>;
  searchParams: Promise<DateScope>;
}) {
  const [{ runId, unitId }, scope] = await Promise.all([params, searchParams]);
  return <TollMatchUnit id={runId} unit={unitId} scope={scope} />;
}
