import { TollMatchTrip } from '@/components/tollmatch/evidence-views';
import type { DateScope } from '@/services/tollmatch-api';

export default async function TripPage({
  params,
  searchParams,
}: {
  params: Promise<{ runId: string; tripId: string }>;
  searchParams: Promise<DateScope>;
}) {
  const [{ runId, tripId }, scope] = await Promise.all([params, searchParams]);
  return <TollMatchTrip id={runId} tripId={tripId} scope={scope} />;
}
