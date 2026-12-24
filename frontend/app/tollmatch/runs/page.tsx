import type { Metadata } from 'next';
import { TollMatchRuns } from '@/components/tollmatch/run-views';

export const metadata: Metadata = { title: 'TollMatch run history' };

export default function RunHistoryPage() {
  return <TollMatchRuns />;
}
