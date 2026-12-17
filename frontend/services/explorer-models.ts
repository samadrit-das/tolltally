import { displayCosts } from '@/lib/display-costs';
import type { CurrencyTotal, DateFilters, PricingScenarios, Trip } from '@/types';

export const VEHICLE_CLASSES = [
  { value: '2AxlesAuto', label: 'Passenger vehicle', axles: 2 },
  { value: '2AxlesTruck', label: 'Two-axle truck', axles: 2 },
  { value: '3AxlesTruck', label: 'Three-axle truck', axles: 3 },
  { value: '5AxlesTruck', label: 'Five-axle truck', axles: 5 },
] as const;

export interface VehicleConfig {
  vehicle_id: string;
  name?: string;
  vehicle_name?: string;
  vehicle_type?: string | null;
  tollguru_type?: string | null;
  vehicle_class?: string | null;
  axle_count: number | null;
  license_plate?: string | null;
  description?: string | null;
  latest_gps_timestamp?: string | null;
  updated_at?: string | null;
}

export type VehiclePatch = Partial<Pick<VehicleConfig, 'name' | 'license_plate' | 'description'>> & {
  vehicle_type?: string;
  axle_count?: number;
};

export interface ExplorerMetrics {
  pricing_scenarios?: PricingScenarios;
  trip_count: number;
  distance_km: number;
  toll_count: number;
  vehicle_count: number;
  unpriced_trips: number;
  totals_by_currency: CurrencyTotal[];
  average_costs: Array<CurrencyTotal & { trip_count: number }>;
  currency_neutral_zero_trips: number;
}

export interface ExplorerDate { date: string; metrics: ExplorerMetrics }
type VehicleIdentity = Pick<VehicleConfig, 'vehicle_id' | 'name' | 'vehicle_name' | 'vehicle_type'>;
export interface ExplorerVehicle { vehicle_id: string; vehicle: VehicleIdentity | null; metrics: ExplorerMetrics }
export interface ExplorerOverview { vehicle: VehicleConfig; metrics: ExplorerMetrics; active_dates: number }
export type ExplorerWindow = Pick<DateFilters, 'from' | 'to'>;

export function vehicleName(vehicle: VehicleIdentity) {
  return vehicle.name || vehicle.vehicle_name || vehicle.vehicle_id;
}

export function matchesVehicle(vehicle: VehicleConfig, search: string) {
  const term = search.trim().toLowerCase();
  return [vehicle.vehicle_id, vehicleName(vehicle), vehicle.vehicle_type].some((field) => field?.toLowerCase().includes(term));
}

export function knownTripCosts(trip: Trip): CurrencyTotal[] {
  if (trip.status !== 'completed' || trip.tollCount === null) return [];
  if (trip.costs?.length && trip.costs.every((row) => row.currency && Number.isFinite(row.cost))) return trip.costs;
  if (trip.currency && trip.tollCost !== null && Number.isFinite(trip.tollCost)) return [{ currency: trip.currency, cost: trip.tollCost }];
  return [];
}

export function displayMetrics<T extends { metrics: ExplorerMetrics }>(row: T): T {
  const { metrics } = row;
  if (!metrics.totals_by_currency.some((price) => price.currency === 'CAD')) return row;
  const totals = displayCosts(metrics.totals_by_currency);
  // Count each priced trip once, even if it crossed the border.
  const count = metrics.trip_count - metrics.unpriced_trips;
  const averages = totals.length === 1 && count > 0
    ? [{ currency: totals[0].currency, cost: totals[0].cost / count, trip_count: count }]
    : metrics.average_costs;
  return { ...row, metrics: { ...metrics, totals_by_currency: totals, average_costs: averages } };
}
