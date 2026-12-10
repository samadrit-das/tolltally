'use client';

import { CalendarDays } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { DATA_END, DATA_START } from '@/lib/constants';
import { RANGE_PRESETS, useDateRange } from '@/hooks/use-date-range';

export function DateRangePicker() {
  const { preset, label, customFrom, customTo, setPreset, setCustomRange } = useDateRange();
  const invalidRange = customFrom > customTo;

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
              onClick={() => setPreset(item.value)}
            >
              {item.label}
            </Button>
          ))}
        </fieldset>
        <div className="grid grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <Label htmlFor="range-from">From</Label>
            <Input
              id="range-from"
              type="date"
              min={DATA_START}
              max={DATA_END}
              value={customFrom}
              onChange={(event) => setCustomRange(event.target.value, customTo)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="range-to">To</Label>
            <Input
              id="range-to"
              type="date"
              min={DATA_START}
              max={DATA_END}
              value={customTo}
              onChange={(event) => setCustomRange(customFrom, event.target.value)}
            />
          </div>
        </div>
        {invalidRange ? (
          <p role="alert" className="text-sm text-destructive">
            The start date must be before the end date.
          </p>
        ) : null}
      </PopoverContent>
    </Popover>
  );
}
