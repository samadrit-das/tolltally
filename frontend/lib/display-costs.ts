import type { CurrencyTotal } from '@/types';

// Bank of Canada 2025 annual average, CAD per USD.
// https://www.bankofcanada.ca/rates/exchange/annual-average-exchange-rates/
const configured = Number(process.env.NEXT_PUBLIC_CAD_PER_USD);
const cadPerUsd = Number.isFinite(configured) && configured > 0 ? configured : 1.3978;

export function displayAmount(amount: number, currency: string) {
  return currency === 'CAD' ? amount / cadPerUsd : amount;
}

export function displayCurrency(currency: string) {
  return currency === 'CAD' ? 'USD' : currency;
}

type ChargeRange = { currency: string; min: number; max: number };

export function displayRanges(rows: ChargeRange[]) {
  const ranges = new Map<string, ChargeRange>();
  for (const row of rows) {
    const currency = displayCurrency(row.currency);
    const previous = ranges.get(currency);
    ranges.set(currency, {
      currency,
      min: Math.min(previous?.min ?? Infinity, displayAmount(row.min, row.currency)),
      max: Math.max(previous?.max ?? -Infinity, displayAmount(row.max, row.currency)),
    });
  }
  return [...ranges.values()];
}

// Preserve separate rows for any currency without a known exchange rate.
export function displayCosts(rows: CurrencyTotal[]): CurrencyTotal[] {
  const totals = new Map<string, CurrencyTotal>();
  for (const row of rows) {
    const currency = displayCurrency(row.currency);
    const total = totals.get(currency) ?? { currency, cost: 0 };
    total.cost += displayAmount(row.cost, row.currency);
    if (row.toll_count != null) total.toll_count = (total.toll_count ?? 0) + row.toll_count;
    totals.set(currency, total);
  }
  return [...totals.values()];
}

export function displayPrice(cost: number | null, currency: string | null, rows?: CurrencyTotal[]) {
  const costs = displayCosts(rows ?? []);
  if (costs.length === 1) return { ...costs[0], costs };
  if (costs.length > 1) return { cost: null, currency: null, costs };
  if (cost === null || !currency) return { cost, currency, costs };
  return { cost: displayAmount(cost, currency), currency: displayCurrency(currency), costs };
}
