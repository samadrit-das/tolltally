import { format, parseISO } from 'date-fns';

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const usdCompact = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  maximumFractionDigits: 1,
});
const integer = new Intl.NumberFormat('en-US');
const decimal = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 });
const utcDateTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'UTC',
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});
const utcTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'UTC',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

export const formatCurrency = (value: number) => usd.format(value);
export const formatCompactCurrency = (value: number) => usdCompact.format(value);
export const formatInteger = (value: number) => integer.format(value);
export const formatDecimal = (value: number) => decimal.format(value);
export const formatKm = (value: number) => `${decimal.format(value)} km`;
export const formatPercent = (value: number) => `${value.toFixed(1)}%`;

export function formatDateTime(isoTimestamp: string): string {
  return `${utcDateTime.format(new Date(isoTimestamp))} UTC`;
}

export function formatTime(isoTimestamp: string): string {
  return `${utcTime.format(new Date(isoTimestamp))} UTC`;
}

export function formatDateKey(dateKey: string): string {
  return format(parseISO(dateKey), 'MMM d, yyyy');
}

export function formatShortDateKey(dateKey: string): string {
  return format(parseISO(dateKey), 'MMM d');
}

export function formatDuration(totalMinutes: number): string {
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}

export function formatCostPerKm(value: number | null): string {
  return value === null ? '—' : `$${value.toFixed(3)}/km`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
