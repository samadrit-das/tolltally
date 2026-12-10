'use client';

import type { ReactNode } from 'react';
import { Toaster } from 'sonner';
import { DateRangeProvider } from '@/hooks/use-date-range';

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <DateRangeProvider>
      {children}
      <Toaster position="top-right" closeButton richColors />
    </DateRangeProvider>
  );
}
