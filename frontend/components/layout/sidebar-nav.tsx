'use client';

import Link from 'next/link';
import type { LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import { WorkspaceBrand } from './workspace-brand';

export interface SidebarItem {
  href: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
}

interface SidebarNavProps {
  items: SidebarItem[];
  tollMatch?: boolean;
  onNavigate?: () => void;
}

export function SidebarNav({ items, tollMatch = false, onNavigate }: SidebarNavProps) {
  return (
    <div className="flex h-full flex-col gap-6 overflow-y-auto p-4">
      <div className="pt-2">
        <WorkspaceBrand tollMatch={tollMatch} onNavigate={onNavigate} />
      </div>

      <nav aria-label={tollMatch ? 'TollMatch navigation' : 'TollTally navigation'}>
        <ul className="flex flex-col gap-1">
          {items.map(({ href, label, icon: Icon, active }) => (
            <li key={href}>
              <Link
                href={href}
                onClick={onNavigate}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium text-sidebar-foreground transition-colors',
                  tollMatch ? 'hover:bg-soft-mint' : 'hover:bg-sidebar-accent',
                  active && 'bg-card text-sidebar-accent-foreground surface-card',
                )}
              >
                <Icon className={cn('size-4', active ? (tollMatch ? 'text-soft-mint-foreground' : 'text-link') : 'text-muted-foreground')} aria-hidden />
                {label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
