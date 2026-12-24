'use client';

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import useSWR from 'swr';
import { shiftDateKey } from '@/lib/dates';
import { formatDateKey } from '@/lib/format';
import { api } from '@/services/api';
import type { DateFilters } from '@/types';

export type RangePreset = 'all' | '7d' | '30d' | '60d' | 'custom';

export const RANGE_PRESETS: Array<{ value: Exclude<RangePreset, 'custom'>; label: string; days: number | null }> = [
  { value: 'all', label: 'All time', days: null },
  { value: '7d', label: 'Last 7 days', days: 7 },
  { value: '30d', label: 'Last 30 days', days: 30 },
  { value: '60d', label: 'Last 60 days', days: 60 },
];

interface DateRangeContextValue {
  preset: RangePreset;
  filters: DateFilters;
  label: string;
  customFrom: string;
  customTo: string;
  latestDate: string | null | undefined;
  latestDateError: boolean;
  setPreset: (preset: RangePreset) => void;
  setCustomRange: (from: string, to: string) => void;
}

const DateRangeContext = createContext<DateRangeContextValue | null>(null);

/** Global reporting window shared by every page that aggregates trips and tolls. */
export function DateRangeProvider({ children }: { children: ReactNode }) {
  const [preset, setPreset] = useState<RangePreset>('all');
  const { data: latestDate, error } = useSWR('latest-reporting-date', () => api.getLatestReportingDate());
  const [customRange, setCustom] = useState<DateFilters | null>(null);
  const customFrom = customRange?.from ?? (latestDate ? shiftDateKey(latestDate, -29) : '');
  const customTo = customRange?.to ?? latestDate ?? '';

  const filters = useMemo<DateFilters>(() => {
    if (preset === 'all') return {};
    if (preset === 'custom') return { from: customFrom, to: customTo };
    if (!latestDate) return {};
    const days = RANGE_PRESETS.find((item) => item.value === preset)?.days ?? 30;
    return { from: shiftDateKey(latestDate, -(days - 1)), to: latestDate };
  }, [preset, customFrom, customTo, latestDate]);

  const label = useMemo(() => {
    if (preset === 'custom') return `${formatDateKey(customFrom)} – ${formatDateKey(customTo)}`;
    return RANGE_PRESETS.find((item) => item.value === preset)?.label ?? 'All time';
  }, [preset, customFrom, customTo]);

  const setCustomRange = useCallback((from: string, to: string) => {
    setCustom({ from, to });
    setPreset('custom');
  }, []);

  const value = useMemo<DateRangeContextValue>(
    () => ({ preset, filters, label, customFrom, customTo, latestDate, latestDateError: Boolean(error), setPreset, setCustomRange }),
    [preset, filters, label, customFrom, customTo, latestDate, error, setCustomRange],
  );

  return <DateRangeContext.Provider value={value}>{children}</DateRangeContext.Provider>;
}

export function useDateRange(): DateRangeContextValue {
  const context = useContext(DateRangeContext);
  if (!context) throw new Error('useDateRange must be used within DateRangeProvider');
  return context;
}
