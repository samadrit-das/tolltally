import { formatCurrency } from '@/lib/format';
import type { PricingScenario, PricingScenarios } from '@/types';

export function scenarioValue(scenario?: PricingScenario, compact = false) {
  if (!scenario?.known_trips) return 'Unavailable';
  if (!scenario.totals_by_currency.length) return '0.00';
  return scenario.totals_by_currency.map(({ cost, currency }) =>
    formatCurrency(cost, currency, undefined, { compact }),
  ).join(' · ');
}

export const DISPLAY_SCENARIOS = [
  ['minimum_toll_cost', 'Minimum Toll'],
  ['maximum_toll_cost', 'Maximum Toll'],
  ['express_lane_toll', 'Express Lane Toll'],
] as const;

export function TollPriceScenarios({ prices }: { prices?: PricingScenarios }) {
  return (
    <span className="flex flex-wrap gap-x-4 gap-y-1">
      {DISPLAY_SCENARIOS.map(([field, label]) => {
        const scenario = prices?.[field];
        return <span key={field} className="tabular-nums">
          <span className="font-medium">{label}</span>{' '}{scenarioValue(scenario)}
          {scenario && scenario.known_trips > 0 && scenario.unknown_trips > 0 ? ` (${scenario.unknown_trips} unknown)` : null}
        </span>;
      })}
    </span>
  );
}
