import { TollMatchTrip } from '@/components/tollmatch/evidence-views';
import type { DateScope } from '@/services/tollmatch-api';
import type { TripEvidence } from '@/components/tollmatch/evidence-views';

export default async function TripPage({
  params,
  searchParams,
}: {
  params: Promise<{ runId: string; tripId: string }>;
  searchParams: Promise<DateScope & TripEvidence>;
}) {
  const [{ runId, tripId }, { from, to, evidence, toll_time, toll_event, toll_zone }] = await Promise.all([params, searchParams]);
  return <TollMatchTrip id={runId} tripId={tripId} scope={{ from, to }} context={{ evidence, toll_time, toll_event, toll_zone }} />;
}
