import type { Metadata } from 'next';
import { IntelligenceView } from '@/components/intelligence/intelligence-view';

export const metadata: Metadata = {
  title: 'Toll intelligence',
};

export default function IntelligencePage() {
  return <IntelligenceView />;
}
