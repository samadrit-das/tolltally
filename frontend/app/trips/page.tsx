import type { Metadata } from 'next';
import { TripsView } from '@/components/trips/trips-view';

export const metadata: Metadata = {
  title: 'Trips',
};

export default function TripsPage() {
  return <TripsView />;
}
