import { sumMoney } from '@/lib/money';
import type { CurrencyTotal, PageParams, SortDirection, Trip } from '@/types';

export function groupBy<T, K>(rows: T[], keyOf: (row: T) => K): Map<K, T[]> {
  const groups = new Map<K, T[]>();
  for (const row of rows) {
    const key = keyOf(row);
    const group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  return groups;
}

export function totalCosts(rows: CurrencyTotal[]) {
  const costs = [...groupBy(rows, (row) => row.currency)].map(([currency, group]) => ({
    currency, cost: sumMoney(group.map((row) => row.cost)),
  }));
  return { costs, total: costs.length > 1 ? null : costs[0]?.cost ?? 0, currency: costs.length === 1 ? costs[0].currency : null };
}

export function tollCosts(rows: Array<{ currency: string; calculatedToll: number }>) {
  return totalCosts(rows.map((row) => ({
    currency: row.currency,
    cost: row.calculatedToll,
  })));
}

export function tripCosts(trip: Trip): CurrencyTotal[] {
  if (trip.costs?.length) return trip.costs;
  return trip.tollCost !== null && trip.currency ? [{ currency: trip.currency, cost: trip.tollCost }] : [];
}

export function matchesSearch(search: string | undefined, ...fields: Array<string | null>) {
  const terms = search?.trim().toLowerCase().split(/\s+/).filter(Boolean) ?? [];
  const text = fields.filter(Boolean).join(' ').toLowerCase();
  return terms.every((term) => text.includes(term));
}

export function pageRows<T>(rows: T[], { page = 1, pageSize = 50 }: PageParams) {
  return { items: rows.slice((page - 1) * pageSize, page * pageSize), total: rows.length, page, pageSize, pageCount: Math.ceil(rows.length / pageSize) };
}

export function sortRows<T extends { id: string }, K extends keyof T>(rows: T[], key: K, direction: SortDirection = 'desc') {
  return rows.sort((a, b) => {
    const one = a[key];
    const two = b[key];
    if (one == null || two == null) return one == null && two == null ? a.id.localeCompare(b.id) : one == null ? 1 : -1;
    const comparison = one < two ? -1 : one > two ? 1 : a.id.localeCompare(b.id);
    return direction === 'asc' ? comparison : -comparison;
  });
}

