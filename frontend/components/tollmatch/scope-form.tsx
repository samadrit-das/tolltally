'use client';

import { CalendarDays } from 'lucide-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import type { DateScope } from '@/services/tollmatch-api';

export function TollDateForm({ scope, onChange }: { scope: DateScope; onChange: (scope: DateScope) => void }) {
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState(scope.from ?? '');
  const [to, setTo] = useState(scope.to ?? '');
  const [invalid, setInvalid] = useState(false);

  const rangeLabel = scope.from && scope.to ? `${scope.from} – ${scope.to}`
    : scope.from ? `From ${scope.from}` : scope.to ? `Through ${scope.to}` : 'Toll dates';

  return <Popover open={open} onOpenChange={(next) => {
    setOpen(next);
    if (next) {
      setFrom(scope.from ?? '');
      setTo(scope.to ?? '');
      setInvalid(false);
    }
  }}>
    <PopoverTrigger render={<Button variant="outline" size="sm" />}><CalendarDays aria-hidden /> {rangeLabel}</PopoverTrigger>
    <PopoverContent align="end">
      <form className="grid gap-2" onSubmit={(event) => {
        event.preventDefault();
        const reversed = Boolean(from && to && from > to);
        setInvalid(reversed);
        if (!reversed) {
          setOpen(false);
          onChange({ from: from || undefined, to: to || undefined });
        }
      }}>
        <label className="grid gap-1 text-xs font-medium">From (UTC)
          <Input type="date" value={from} onChange={(event) => setFrom(event.target.value)} />
        </label>
        <label className="grid gap-1 text-xs font-medium">Through (UTC)
          <Input type="date" value={to} onChange={(event) => setTo(event.target.value)} />
        </label>
        {invalid && <p role="alert" className="text-xs text-destructive">Choose an end date on or after the start date.</p>}
        <div className="flex gap-2">
          <Button type="submit" size="sm">Apply dates</Button>
          {(from || to || scope.from || scope.to) && <Button type="button" size="sm" variant="ghost" onClick={() => {
            setOpen(false);
            onChange({});
          }}>Clear dates</Button>}
        </div>
      </form>
    </PopoverContent>
  </Popover>;
}
