'use client';

import { Search } from 'lucide-react';
import { useId } from 'react';
import { Input } from '@/components/ui/input';

export function VehicleSearch({ value, onChange, controls }: { value: string; onChange: (value: string) => void; controls?: string }) {
  const id = useId();
  return (
    <div className="relative w-full sm:max-w-sm">
      <label className="sr-only" htmlFor={id}>Search vehicles by ID, name, or type</label>
      <Search aria-hidden className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
      {/* Browser writing assistants can annotate this input before React hydrates. */}
      <Input
        id={id}
        aria-controls={controls}
        type="search"
        className="pl-9"
        placeholder="Search by ID, name, or type"
        spellCheck={false}
        suppressHydrationWarning
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}
