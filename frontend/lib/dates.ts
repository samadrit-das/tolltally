import {
  addDays,
  addMonths,
  addWeeks,
  differenceInCalendarDays,
  format,
  parseISO,
  startOfMonth,
  startOfWeek,
} from 'date-fns';
import type { DateFilters, TrendGranularity } from '@/types';

const DATE_KEY_FORMAT = 'yyyy-MM-dd';

/** Returns the UTC calendar day (YYYY-MM-DD) of an ISO timestamp. */
export function toDateKey(isoTimestamp: string): string {
  return isoTimestamp.slice(0, 10);
}

export function shiftDateKey(dateKey: string, days: number): string {
  return format(addDays(parseISO(dateKey), days), DATE_KEY_FORMAT);
}

export function countDaysInclusive(from: string, to: string): number {
  return differenceInCalendarDays(parseISO(to), parseISO(from)) + 1;
}

export function isDateInRange(dateKey: string, filters: DateFilters): boolean {
  return (!filters.from || dateKey >= filters.from) && (!filters.to || dateKey <= filters.to);
}

export function bucketStartKey(dateKey: string, granularity: TrendGranularity): string {
  const date = parseISO(dateKey);
  if (granularity === 'week') return format(startOfWeek(date, { weekStartsOn: 1 }), DATE_KEY_FORMAT);
  if (granularity === 'month') return format(startOfMonth(date), DATE_KEY_FORMAT);
  return dateKey;
}

function nextBucketKey(bucketKey: string, granularity: TrendGranularity): string {
  const date = parseISO(bucketKey);
  if (granularity === 'week') return format(addWeeks(date, 1), DATE_KEY_FORMAT);
  if (granularity === 'month') return format(addMonths(date, 1), DATE_KEY_FORMAT);
  return format(addDays(date, 1), DATE_KEY_FORMAT);
}

/** Every bucket start between two days, so charts show continuous series with empty periods. */
export function enumerateBucketKeys(from: string, to: string, granularity: TrendGranularity): string[] {
  const keys: string[] = [];
  const end = bucketStartKey(to, granularity);
  let cursor = bucketStartKey(from, granularity);
  while (cursor <= end) {
    keys.push(cursor);
    cursor = nextBucketKey(cursor, granularity);
  }
  return keys;
}

export function utcHourOf(isoTimestamp: string): number {
  return new Date(isoTimestamp).getUTCHours();
}
