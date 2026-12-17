import { format, parseISO } from 'date-fns';
import type { CurrencyTotal } from '@/types';
import { displayCosts } from './display-costs';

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

export function formatCurrency(
  value: number | null,
  currency: string | null = 'USD',
  costs?: CurrencyTotal[],
  options?: { compact?: boolean },
): string {
  if (costs?.length) {
    return displayCosts(costs).map((row) => formatCurrency(row.cost, row.currency, undefined, options)).join(' · ');
  }
  if (value === null) return '—';
  if (currency === 'USD') return (options?.compact && Math.abs(value) >= 1000 ? usdCompact : usd).format(value);
  if (!currency) return decimal.format(value);
  return /^[A-Z]{3}$/.test(currency) ? new Intl.NumberFormat('en-US', { style: 'currency', currency, currencyDisplay: 'code' }).format(value) : `${decimal.format(value)} ${currency}`;
}

export const formatCompactCurrency = (value: number, currency = 'USD') => currency === 'USD' ? usdCompact.format(value) : formatCurrency(value, currency);
export const formatInteger = (value: number | null) => value === null ? '—' : integer.format(value);
export const formatDecimal = (value: number) => decimal.format(value);
export const formatKm = (value: number) => `${decimal.format(value)} km`;
export const formatPercent = (value: number) => `${value.toFixed(1)}%`;

export function formatDateTime(isoTimestamp: string | null): string {
  return isoTimestamp && Number.isFinite(Date.parse(isoTimestamp)) ? `${utcDateTime.format(new Date(isoTimestamp))} UTC` : '—';
}

export function formatTime(isoTimestamp: string | null): string {
  return isoTimestamp && Number.isFinite(Date.parse(isoTimestamp)) ? `${utcTime.format(new Date(isoTimestamp))} UTC` : '—';
}

export function formatDateKey(dateKey: string): string {
  return format(parseISO(dateKey), 'MMM d, yyyy');
}

export function formatShortDateKey(dateKey: string): string {
  return format(parseISO(dateKey), 'MMM d');
}

export function formatDuration(totalMinutes: number): string {
  const rounded = Math.round(totalMinutes);
  const hours = Math.floor(rounded / 60);
  const minutes = rounded % 60;
  return hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}

export function formatCostPerKm(value: number | null, currency: string | null = 'USD'): string {
  if (value === null) return '—';
  const amount = value.toFixed(3);
  return `${currency === 'USD' ? `$${amount}` : [amount, currency].filter(Boolean).join(' ')}/km`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
