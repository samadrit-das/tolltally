import type { CurrencyTotal, DateFilters, Trip } from '@/types';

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
