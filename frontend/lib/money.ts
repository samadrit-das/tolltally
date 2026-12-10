export function roundMoney(value: number): number {
  return Math.round(value * 100) / 100;
}

/** Sums currency amounts in whole cents to avoid floating-point drift in totals. */
export function sumMoney(values: number[]): number {
  return Math.round(values.reduce((total, value) => total + Math.round(value * 100), 0)) / 100;
}

export function roundKm(value: number): number {
  return Math.round(value * 10) / 10;
}
