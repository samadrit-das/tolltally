import type { Metadata } from 'next';
import { TollMatchRuns } from '@/components/tollmatch/run-views';

export const metadata: Metadata = { title: 'TollMatch' };

export default function TollMatchPage() {
  return <TollMatchRuns />;
}
