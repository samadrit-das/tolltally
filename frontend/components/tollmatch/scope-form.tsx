'use client';

import { CalendarDays } from 'lucide-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { DateScope } from '@/services/tollmatch-api';

export function TollDateForm({ scope, onChange }: { scope: DateScope; onChange: (scope: DateScope) => void }) {
  const [from, setFrom] = useState(scope.from ?? '');
  const [to, setTo] = useState(scope.to ?? '');
  const [invalid, setInvalid] = useState(false);

  return <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
    event.preventDefault();
    const reversed = Boolean(from && to && from > to);
    setInvalid(reversed);
    if (!reversed) onChange({ from: from || undefined, to: to || undefined });
  }}>
    <label className="grid gap-1 text-xs font-medium">From (UTC)
      <Input type="date" value={from} onChange={(event) => setFrom(event.target.value)} />
    </label>
    <label className="grid gap-1 text-xs font-medium">Through (UTC)
      <Input type="date" value={to} onChange={(event) => setTo(event.target.value)} />
    </label>
    <Button type="submit" variant="outline"><CalendarDays aria-hidden /> Apply dates</Button>
    {(from || to) && <Button type="button" variant="ghost" onClick={() => {
      setFrom('');
      setTo('');
      setInvalid(false);
      onChange({});
    }}>Clear dates</Button>}
    {invalid && <p role="alert" className="w-full text-sm text-destructive">Choose an end date on or after the start date.</p>}
  </form>;
}
