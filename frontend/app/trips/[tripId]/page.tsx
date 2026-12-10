import type { Metadata } from 'next';
import { TripDetailView } from '@/components/trips/trip-detail-view';

export const metadata: Metadata = {
  title: 'Trip detail',
};

export default async function TripDetailPage({ params }: { params: Promise<{ tripId: string }> }) {
  const { tripId } = await params;
  return <TripDetailView tripId={tripId} />;
}
