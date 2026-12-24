'use client';

import useSWR, { mutate } from 'swr';
import { useDateRange } from '@/hooks/use-date-range';
import { api, isHttpMode } from '@/services/api';
import { getVehicleConfiguration } from '@/services/http-api';
import type {
  FleetSummary,
  TollFilters,
  TripFilters,
  TrendGranularity,
  VehicleFilters,
} from '@/types';

type WithoutDates<T> = Omit<T, 'from' | 'to'>;

function useApiData<T>(key: unknown[] | null, fetcher: () => Promise<T>) {
  return useSWR<T>(key, fetcher);
}

/** Revalidates every cached query after a write, so all pages reflect the same records. */
export function refreshAllData() {
  return mutate(() => true);
}

export function useFleetSummary(initial?: FleetSummary) {
  const { filters } = useDateRange();
  const fallbackData = !filters.from && !filters.to ? initial : undefined;
  return useSWR(['fleet-summary', filters], () => api.getSummary(filters), {
    fallbackData,
    revalidateIfStale: !fallbackData,
  });
}

export function useTollTrends(granularity: TrendGranularity) {
  const { filters } = useDateRange();
  return useApiData(['toll-trends', filters, granularity], () => api.getTollTrends({ ...filters, granularity }));
}

export function useTollFrequency() {
  const { filters } = useDateRange();
  return useApiData(['toll-frequency', filters], () => api.getTollFrequency({ ...filters, granularity: 'day' }));
}

export function useExpenseDistribution() {
  const { filters } = useDateRange();
  return useApiData(['expense-distribution', filters], () => api.getExpenseDistribution(filters));
}

export function useVehicleRanking(limit = 8) {
  const { filters } = useDateRange();
  return useApiData(['vehicle-ranking', filters, limit], () => api.getVehicleRanking({ ...filters, limit }));
}

export function useFacilityActivity() {
  const { filters } = useDateRange();
  return useApiData(['facility-activity', filters], () => api.getFacilityActivity(filters));
}

export function useHourlyCosts(vehicleId?: string) {
  const { filters } = useDateRange();
  const scope = { ...filters, vehicleId };
  return useApiData(['hourly-costs', scope], () => api.getHourlyCosts(scope));
}

export function useVehicles(extra: WithoutDates<VehicleFilters> = {}) {
  const { filters } = useDateRange();
  const query = { ...filters, ...extra };
  return useApiData(['vehicles', query], () => api.getVehicles(query));
}

/** Vehicle configuration ignores the reporting window: settings must always show every vehicle. */
export function useVehicleConfig() {
  return useApiData(['vehicle-config'], () => isHttpMode ? getVehicleConfiguration() : api.getVehicles({}));
}

export function useVehicle(id: string | null) {
  const { filters } = useDateRange();
  return useApiData(id ? ['vehicle', id, filters] : null, () => api.getVehicle(id ?? '', filters));
}

export function useTrips(extra: WithoutDates<TripFilters> = {}) {
  const { filters } = useDateRange();
  const query = { ...filters, ...extra };
  return useApiData(['trips', query], () => api.getTrips(query));
}

export function useTripSummary(extra: WithoutDates<TripFilters> = {}) {
  const { filters } = useDateRange();
  const scope = { ...filters, ...extra };
  return useApiData(['trip-summary', scope], () => api.getTripSummary(scope));
}

export function useTrip(id: string) {
  return useSWR(['trip', id], () => api.getTrip(id));
}

export function useFlaggedTrips() {
  const { filters } = useDateRange();
  return useApiData(['flagged-trips', filters], () => api.getFlaggedTrips(filters));
}

export function useTolls(extra: WithoutDates<TollFilters> = {}) {
  const { filters } = useDateRange();
  const query = { ...filters, ...extra };
  return useApiData(['tolls', query], () => api.getTolls(query));
}

export function useTollSummary(vehicleId?: string) {
  const { filters } = useDateRange();
  const scope = { ...filters, vehicleId };
  return useApiData(['toll-summary', scope], () => api.getTollSummary(scope));
}

export function useToll(id: string | null) {
  return useSWR(id ? ['toll', id] : null, () => api.getToll(id!));
}

export function useImportJobs() {
  return useApiData(['import-jobs'], () => api.getImportStatus());
}

export function useExpensiveRoads(vehicleId?: string) {
  const { filters } = useDateRange();
  const scope = { ...filters, vehicleId };
  return useApiData(['expensive-roads', scope], () => api.getExpensiveRoads(scope));
}

export function useGpsHealth() {
  const { filters } = useDateRange();
  return useApiData(['gps-health', filters], () => api.getGpsHealth(filters));
}

export function useCostPerKm() {
  const { filters } = useDateRange();
  return useApiData(['cost-per-km', filters], () => api.getCostPerKm(filters));
}

export function useRecurringRoutes() {
  const { filters } = useDateRange();
  return useApiData(['recurring-routes', filters], () => api.getRecurringRoutes(filters));
}

export function useSavingsOpportunities() {
  const { filters } = useDateRange();
  return useApiData(['savings', filters], () => api.getSavingsOpportunities(filters));
}

export function useDailyVehicleSummary(vehicleId?: string) {
  const { filters } = useDateRange();
  const scope = { ...filters, vehicleId };
  return useApiData(['daily-vehicle-summary', scope], () => api.getDailyVehicleSummary(scope));
}
