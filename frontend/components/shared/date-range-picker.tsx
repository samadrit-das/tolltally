'use client';

import { CalendarDays } from 'lucide-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { DATA_END, DATA_START } from '@/lib/constants';
import { RANGE_PRESETS, useDateRange } from '@/hooks/use-date-range';
import { isHttpMode } from '@/services/api';

export function DateRangePicker() {
  const { preset, label, filters, customFrom, customTo, latestDate, latestDateError, setPreset } = useDateRange();
  const from = filters.from ?? customFrom;
  const to = filters.to ?? customTo;

  return (
    <Popover>
      <PopoverTrigger render={<Button variant="outline" size="sm" className="gap-2" />}>
        <CalendarDays className="size-4" aria-hidden />
        <span>{label}</span>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 space-y-4 p-4">
        <fieldset className="grid grid-cols-2 gap-2">
          <legend className="sr-only">Reporting period</legend>
          {RANGE_PRESETS.map((item) => (
            <Button
              key={item.value}
              variant={preset === item.value ? 'default' : 'outline'}
              size="sm"
              aria-pressed={preset === item.value}
              disabled={item.days !== null && !latestDate}
              onClick={() => setPreset(item.value)}
            >
              {item.label}
            </Button>
          ))}
        </fieldset>
        <p className="text-xs text-muted-foreground">
          {latestDate ? `Presets end on ${latestDate} UTC.`
            : latestDateError ? 'Could not load the last reporting date.'
              : latestDate === null ? 'No trips have been recorded yet.' : 'Finding the last reporting date…'}
        </p>
        <CustomRange key={`${preset}:${from}:${to}`} initialFrom={from} initialTo={to} />
      </PopoverContent>
    </Popover>
  );
}

function CustomRange({ initialFrom, initialTo }: { initialFrom: string; initialTo: string }) {
  const { setCustomRange } = useDateRange();
  const [from, setFrom] = useState(initialFrom);
  const [to, setTo] = useState(initialTo);
  const invalidRange = Boolean(from && to && from > to);

  return (
    <form className="space-y-3" onSubmit={(event) => {
      event.preventDefault();
      if (from && to && !invalidRange) setCustomRange(from, to);
    }}>
      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-1.5">
          <Label htmlFor="range-from">From</Label>
          <Input
            id="range-from"
            type="date"
            min={isHttpMode ? undefined : DATA_START}
            max={isHttpMode ? undefined : DATA_END}
            value={from}
            onChange={(event) => setFrom(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="range-to">To</Label>
          <Input
            id="range-to"
            type="date"
            min={isHttpMode ? undefined : DATA_START}
            max={isHttpMode ? undefined : DATA_END}
            value={to}
            onChange={(event) => setTo(event.target.value)}
          />
        </div>
      </div>
      {invalidRange ? (
        <p role="alert" className="text-sm text-destructive">
          The start date must be on or before the end date.
        </p>
      ) : null}
      <Button type="submit" size="sm" disabled={!from || !to || invalidRange}>Apply range</Button>
    </form>
  );
}
