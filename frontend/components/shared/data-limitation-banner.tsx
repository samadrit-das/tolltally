'use client';

import { Database, Info } from 'lucide-react';
import { isHttpMode } from '@/services/api';

/**
 * Live imports can be incomplete when the connected MongoDB instance reaches
 * its storage limit. Demo mode intentionally stays quiet because it contains
 * the complete seeded dataset.
 *
 * Set NEXT_PUBLIC_SHOW_DATA_LIMITATION_BANNER=false when the live database is
 * known to be complete (for example, in a production deployment with more
 * storage).
 */
const showBanner = isHttpMode && process.env.NEXT_PUBLIC_SHOW_DATA_LIMITATION_BANNER !== 'false';

export function DataLimitationBanner() {
  if (!showBanner) return null;

  return (
    <aside
      role="status"
      aria-label="Data availability notice"
      className="flex items-start gap-3 rounded-2xl border border-soft-yellow-foreground/20 bg-soft-yellow px-4 py-3 text-soft-yellow-foreground"
    >
      <Database className="mt-0.5 size-5 shrink-0" aria-hidden />
      <div className="min-w-0">
        <p className="flex items-center gap-2 text-sm font-semibold">
          <Info className="size-4" aria-hidden />
          Data availability notice
        </p>
        <p className="mt-1 text-sm">
          Some live dashboard data may be incomplete because the connected MongoDB storage is constrained only 10 vehicles data is there. The demo view in my local contains the full dataset if you need a complete review.
        </p>
      </div>
    </aside>
  );
}
