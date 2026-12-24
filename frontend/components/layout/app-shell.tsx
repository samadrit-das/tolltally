'use client';

import { usePathname } from 'next/navigation';
import { useState, type ReactNode } from 'react';
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet';
import { isNavPath, isTollMatchPath, NAV_ITEMS } from '@/lib/navigation';
import { cn } from '@/lib/utils';
import { SidebarNav } from './sidebar-nav';
import { TollMatchSidebar } from './tollmatch-sidebar';
import { Topbar } from './topbar';

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const tollMatch = isTollMatchPath(pathname);
  const items = NAV_ITEMS.map((item) => ({ ...item, active: isNavPath(pathname, item.href) }));
  const closeMenu = () => setMobileNavOpen(false);
  const renderSidebar = (onNavigate?: () => void) => tollMatch
    ? <TollMatchSidebar pathname={pathname} onNavigate={onNavigate} />
    : <SidebarNav items={items} onNavigate={onNavigate} />;

  return (
    <div className="flex min-h-screen bg-background">
      <a
        href="#main-content"
        className="sr-only z-50 rounded-md bg-card px-3 py-2 text-sm font-medium focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>

      <aside className={cn('hidden w-64 shrink-0 border-r border-sidebar-border md:sticky md:top-0 md:flex md:h-screen md:flex-col',
        tollMatch ? 'bg-soft-mint/45' : 'bg-sidebar')}>
        {renderSidebar()}
      </aside>

      <Sheet open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
        <SheetContent side="left" className={cn('w-72 p-0', tollMatch ? 'bg-soft-mint' : 'bg-sidebar')}>
          <SheetTitle className="sr-only">{tollMatch ? 'TollMatch navigation' : 'TollTally navigation'}</SheetTitle>
          {renderSidebar(closeMenu)}
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar
          tollMatch={tollMatch}
          showDateRange={!tollMatch && Boolean(items.find((item) => item.active)?.usesDateRange)}
          onOpenMenu={() => setMobileNavOpen(true)}
        />
        <main id="main-content" className="flex-1 px-4 py-6 md:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}
