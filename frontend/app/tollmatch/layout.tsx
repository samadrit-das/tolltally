import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: { default: 'TollMatch', template: '%s · TollMatch' },
};

export default function TollMatchLayout({ children }: { children: ReactNode }) {
  return children;
}
