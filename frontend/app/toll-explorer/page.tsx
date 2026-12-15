import type { Metadata } from 'next';
import { TollExplorerView } from '@/components/explorer/toll-explorer-view';

export const metadata: Metadata = { title: 'Toll Explorer' };

export default function TollExplorerPage() {
  return <TollExplorerView />;
}
