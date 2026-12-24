import Link from 'next/link';
import { ArrowRightLeft, Gauge, ScanLine } from 'lucide-react';
import { cn } from '@/lib/utils';

export function WorkspaceBrand({ tollMatch, onNavigate }: { tollMatch: boolean; onNavigate?: () => void }) {
  const brand = tollMatch ? 'TollMatch' : 'TollTally';
  const destination = tollMatch ? 'TollTally' : 'TollMatch';
  const Logo = tollMatch ? ScanLine : Gauge;

  return <div className="flex items-center gap-2">
    <Link href={tollMatch ? '/tollmatch' : '/'} onClick={onNavigate} className="flex shrink-0 items-center gap-2 rounded-lg">
      <span className={cn('flex size-8 items-center justify-center rounded-xl',
        tollMatch ? 'bg-soft-mint-foreground text-white' : 'bg-primary text-primary-foreground')}>
        <Logo className="size-[18px]" aria-hidden />
      </span>
      <span className="text-sm font-semibold tracking-tight text-sidebar-foreground">{brand}</span>
    </Link>
    <Link href={tollMatch ? '/' : '/tollmatch'} onClick={onNavigate} aria-label={`Switch to ${destination}`}
      className={cn('inline-flex min-h-8 shrink-0 items-center gap-1 rounded-lg border px-2 text-xs font-semibold transition-colors',
        tollMatch ? 'bg-card text-link hover:bg-soft-blue' : 'border-soft-mint-foreground/20 bg-soft-mint text-soft-mint-foreground hover:bg-soft-mint/60')}>
      <ArrowRightLeft aria-hidden className="size-3" /> {destination}
    </Link>
  </div>;
}
