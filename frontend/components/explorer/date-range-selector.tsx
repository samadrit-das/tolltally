'use client';

import { useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useDateRange } from '@/hooks/use-date-range';
import type { ExplorerWindow } from '@/services/explorer-models';

export function DateRangeSelector({ onApply, optional = false }: { onApply: () => void; optional?: boolean }) {
  const { filters, setPreset, setCustomRange } = useDateRange();
  return <DateRangeForm key={`${filters.from ?? ''}:${filters.to ?? ''}`} value={filters} optional={optional} onApply={({ from, to }) => {
    if (from && to) setCustomRange(from, to);
    else setPreset('all');
    onApply();
  }} />;
}

function DateRangeForm({ value, onApply, optional }: { value: ExplorerWindow; onApply: (window: ExplorerWindow) => void; optional: boolean }) {
  const id = useId();
  const [range, setRange] = useState(Boolean(value.from && value.to && value.from !== value.to));
  const [from, setFrom] = useState(value.from ?? '');
  const [to, setTo] = useState(value.to ?? '');
  const [error, setError] = useState<string>();
  const showRange = optional || range;

  return (
    <form className="surface-card space-y-4 rounded-xl border bg-card p-4 sm:p-5" onSubmit={(event) => {
      event.preventDefault();
      const end = showRange ? to : from;
      if (!from || !end || from > end) {
        setError(!from || !end ? 'Select the dates to apply.' : 'The end date must be on or after the start date.');
        return;
      }
      setError(undefined);
      onApply({ from, to: end });
    }}>
      {!optional && <div role="group" aria-label="Date selection mode" className="inline-flex rounded-lg bg-secondary p-1">
        {[false, true].map((option) => <Button key={String(option)} type="button" size="sm" variant="ghost" className="aria-pressed:bg-card aria-pressed:shadow-sm" aria-pressed={range === option}
          onClick={() => { setRange(option); setError(undefined); }}>{option ? 'Date Range' : 'Single Date'}</Button>)}
      </div>}
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid gap-2"><Label htmlFor={`${id}-from`}>{showRange ? 'From' : 'Date'}</Label><Input id={`${id}-from`} type="date" value={from} onChange={(event) => setFrom(event.target.value)} /></div>
        {showRange && <div className="grid gap-2"><Label htmlFor={`${id}-to`}>To</Label><Input id={`${id}-to`} type="date" value={to} onChange={(event) => setTo(event.target.value)} /></div>}
        <Button type="submit">Apply Filter</Button>
        {optional && <Button type="button" variant="ghost" onClick={() => { setFrom(''); setTo(''); setError(undefined); onApply({}); }}>All dates</Button>}
      </div>
      <p className="text-xs text-muted-foreground">Dates include trips starting from 00:00 UTC on the first day up to 00:00 UTC after the last day.</p>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </form>
  );
}
