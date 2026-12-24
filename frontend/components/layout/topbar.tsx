'use client';

import { Menu, RotateCcw } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { ConfirmDialog } from '@/components/shared/confirm-dialog';
import { DateRangePicker } from '@/components/shared/date-range-picker';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { refreshAllData } from '@/hooks/use-tolltally';
import { api, isHttpMode } from '@/services/api';
import { cn } from '@/lib/utils';
import { WorkspaceBrand } from './workspace-brand';

interface TopbarProps {
  tollMatch: boolean;
  showDateRange: boolean;
  onOpenMenu: () => void;
}

export function Topbar({ tollMatch, showDateRange, onOpenMenu }: TopbarProps) {
  return (
    <header className={cn('sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 border-b border-border bg-background/90 px-4 py-3 backdrop-blur md:px-8',
      tollMatch && 'md:hidden')}>
      <div className="flex items-center gap-2 md:hidden">
        <Button variant="outline" size="icon" className="md:hidden" onClick={onOpenMenu} aria-label="Open navigation">
          <Menu aria-hidden />
        </Button>
        <WorkspaceBrand tollMatch={tollMatch} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {showDateRange ? <DateRangePicker /> : null}
        {!tollMatch && !isHttpMode && <DemoMenu />}
      </div>
    </header>
  );
}

function DemoMenu() {
  const [resetOpen, setResetOpen] = useState(false);
  const [resetting, setResetting] = useState(false);

  async function resetDemo() {
    setResetting(true);
    try {
      await api.resetDemoData();
      await refreshAllData();
      toast.success('Demo data reset to the original dataset.');
      setResetOpen(false);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not reset demo data.');
    } finally {
      setResetting(false);
    }
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger render={<Button variant="outline" size="sm" />}>Demo data</DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onClick={() => setResetOpen(true)}>
            <RotateCcw aria-hidden />
            Reset demo data
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog
        open={resetOpen}
        onOpenChange={setResetOpen}
        title="Reset demo data?"
        description="Vehicle edits, created vehicles, resolved flags, and demo import history will be removed. The original seeded dataset is restored."
        confirmLabel="Reset data"
        pending={resetting}
        onConfirm={resetDemo}
      />
    </>
  );
}
