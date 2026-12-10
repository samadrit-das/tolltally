'use client';

import Link from 'next/link';
import { Gauge } from 'lucide-react';
import { NAV_ITEMS } from '@/lib/navigation';
import { cn } from '@/lib/utils';

interface SidebarNavProps {
  pathname: string;
  onNavigate?: () => void;
}

export function SidebarNav({ pathname, onNavigate }: SidebarNavProps) {
  return (
    <nav aria-label="Main" className="flex h-full flex-col gap-6 p-4">
      <div className="flex items-center gap-3 px-2 pt-2">
        <span className="flex size-9 items-center justify-center rounded-xl bg-primary text-primary-foreground">
          <Gauge className="size-5" aria-hidden />
        </span>
        <span className="text-base font-semibold tracking-tight text-sidebar-foreground">TollTally</span>
      </div>

      <ul className="flex flex-col gap-1">
        {NAV_ITEMS.map((item) => {
          const active = item.href === '/' ? pathname === '/' : pathname.startsWith(item.href);
          const Icon = item.icon;
          return (
            <li key={item.href}>
              <Link
                href={item.href}
                onClick={onNavigate}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
                  'text-sidebar-foreground hover:bg-sidebar-accent',
                  active && 'bg-card text-sidebar-accent-foreground surface-card',
                )}
              >
                <Icon className={cn('size-4', active ? 'text-primary' : 'text-muted-foreground')} aria-hidden />
                {item.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
