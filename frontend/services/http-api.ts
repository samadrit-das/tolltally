import { displayAmount, displayCosts, displayCurrency, displayPrice } from '@/lib/display-costs';
import { displayMetrics } from './explorer-models';
import { HIGH_COST_TOLL_USD } from '@/lib/constants';
import { bucketStartKey, enumerateBucketKeys, toDateKey } from '@/lib/dates';
import { matchesSearch, groupBy, totalCosts, tollCosts, tripCosts, pageRows, sortRows } from './http-analytics';
import type { DateFilters, FacilityActivity, FleetSummary, ImportResult, TollFilters, TripFilters, TrendFilters } from '@/types';
import type { TollTallyAPI, UploadProgressCallback } from './contract';
import type { ExplorerDate, ExplorerOverview, ExplorerVehicle, ExplorerWindow, VehicleConfig, VehiclePatch } from './explorer-models';
import {
  mapGpsHealth, mapImport, mapPage, mapToll, mapTrip, mapTripDetail, mapVehicle,
  type ApiHeadlines, type ApiImport, type ApiPage, type ApiSummary, type ApiToll, type ApiTrip, type ApiVehicle,
} from './http-models';

export const BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://localhost:8080/api').replace(/\/+$/, '');
type Scope = DateFilters & { vehicleId?: string };
type ImportKind = 'vehicles' | 'gps';
export interface ActiveImport {
  id: string;
  kind: ImportKind | 'recalculation';
  detection?: { processed: number; total: number; detected: number; inserted: number; updated: number } | null;
  file: string;
  stage: 'validating' | 'saving' | 'detecting';
  inserted: number;
  updated: number;
  alreadyPresent: number;
  tripsSaved: number;
}
type QueryValue = string | number | boolean | null | undefined;

export function pathWithQuery(path: string, params: Record<string, QueryValue>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
  }
  return query.size ? `${path}?${query}` : path;
}

function scopeQuery({ from, to, vehicleId }: Scope) {
  return { from, to, vehicle: vehicleId === 'all' ? undefined : vehicleId };
}

async function response(path: string, init?: RequestInit, baseUrl = BASE_URL): Promise<Response> {
  const result = await fetch(`${baseUrl.replace(/\/+$/, '')}${path}`, { cache: 'no-store', ...init });
  if (!result.ok) {
    const body = await result.json().catch(() => null);
    throw new Error(body?.error?.message ?? `Request failed (HTTP ${result.status}).`);
  }
  return result;
}

export async function request<T>(path: string, init?: RequestInit, baseUrl?: string): Promise<T> {
  return (await response(path, init, baseUrl)).json() as Promise<T>;
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
}

async function upload(kind: ImportKind, file: File, onProgress?: UploadProgressCallback): Promise<ImportResult> {
  const body = new FormData();
  body.append('file', file);
  const report = await new Promise<ApiImport>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    if (onProgress) {
      xhr.upload.addEventListener('progress', ({ lengthComputable, loaded, total }) => {
        onProgress(lengthComputable && total > 0 ? Math.min(99, Math.floor(loaded / total * 100)) : null);
      });
      xhr.upload.addEventListener('load', () => onProgress(100));
    }
    xhr.addEventListener('load', () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new Error(xhr.response?.error?.message ?? `Request failed (HTTP ${xhr.status}).`));
      } else if (!xhr.response) {
        reject(new Error('The server returned an invalid import report.'));
      } else {
        resolve(xhr.response as ApiImport);
      }
    });
    xhr.addEventListener('error', () => reject(new Error('The connection to the upload server failed.')));
    xhr.addEventListener('abort', () => reject(new Error('The upload was canceled.')));
    xhr.open('POST', `${BASE_URL}/import/upload/${kind}`);
    xhr.responseType = 'json';
    xhr.send(body);
  });
  return { job: mapImport(report, file.size) };
}

// Share reads issued concurrently by dashboard widgets. Later refreshes read the server again.
const pendingReads = new Map<string, Promise<unknown>>();

function sharedRead<T>(key: string, load: () => Promise<T>): Promise<T> {
  const pending = pendingReads.get(key);
  if (pending) return pending as Promise<T>;
  const read = load().finally(() => pendingReads.delete(key));
  pendingReads.set(key, read);
  return read;
}

async function allPages<T>(path: string, query: Record<string, QueryValue>): Promise<T[]> {
  return sharedRead(pathWithQuery(path, query), async () => {
    const readPage = (page: number) => request<ApiPage<T>>(pathWithQuery(path, { ...query, page, limit: 200 }));
    const first = await readPage(1);
    const rows = [...first.items];
    for (let page = 2; page <= Math.ceil(first.total / first.limit); page++) {
      rows.push(...(await readPage(page)).items);
    }
    return rows;
  });
}

const idPath = (id: string) => encodeURIComponent(id);
const readSummary = (scope: Scope) => {
  const path = pathWithQuery('/summary', scopeQuery(scope));
  return sharedRead(path, async () => {
    const summary = await request<ApiSummary>(path);
    const price = displayPrice(summary.total_toll_cost, summary.currency, summary.totals_by_currency);
    const vehicles = groupBy(summary.cost_by_vehicle, (row) => row.vehicle_id);
    return {
      ...summary, total_toll_cost: price.cost, currency: price.currency, totals_by_currency: price.costs,
      cost_by_vehicle: [...vehicles].flatMap(([vehicle_id, rows]) =>
        displayCosts(rows).map((cost) => ({ ...cost, vehicle_id }))),
    };
  });
};
const readVehicles = (scope: Scope) => {
  const path = pathWithQuery('/vehicles', scopeQuery(scope));
  return sharedRead(path, () => request<ApiVehicle[]>(path));
};
const readTrips = (scope: Scope) => allPages<ApiTrip>('/trips', scopeQuery(scope));
const readTolls = (scope: Scope) => allPages<ApiToll>('/tolls', scopeQuery(scope));

export async function getVehicleConfiguration() {
  const path = '/vehicles?configuration=true';
  return sharedRead(path, async () => {
    const rows = await request<ApiVehicle[]>(path);
    rows.sort((a, b) => (a.created_at ?? '').localeCompare(b.created_at ?? '') || a.vehicle_id.localeCompare(b.vehicle_id));
    return rows.map((row, index) => ({
      ...mapVehicle({ ...row, trip_count: 0, toll_count: 0, total_toll_cost: null, currency: null, totals_by_currency: [] }, []),
      name: row.name?.trim() || row.vehicle_name?.trim() || `Truck ${index + 1}`,
    }));
  });
}

export const explorerApi = {
  vehicles: () => request<VehicleConfig[]>('/vehicles?configuration=true'),
  vehicle: (id: string) => request<VehicleConfig>(`/vehicles/${idPath(id)}?configuration=true`),
  patchVehicle: (id: string, patch: VehiclePatch) => request<VehicleConfig>(`/vehicles/${idPath(id)}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch),
  }),
  dates: (window: ExplorerWindow, page: number, id?: string) => request<ApiPage<ExplorerDate>>(
    pathWithQuery(`/toll-explorer/${id ? 'by-vehicle' : 'by-date'}`, { ...window, vehicle_id: id, page, limit: 15 }),
  ).then((page) => ({ ...page, items: page.items.map(displayMetrics) })),
  dateVehicles: (date: string, page: number) => request<ApiPage<ExplorerVehicle>>(
    pathWithQuery(`/toll-explorer/dates/${idPath(date)}/vehicles`, { page, limit: 15 }),
  ).then((page) => ({ ...page, items: page.items.map(displayMetrics) })),
  trips: (id: string, window: ExplorerWindow, page: number, sort = 'asc') => request<ApiPage<ApiTrip>>(
    pathWithQuery(`/vehicles/${idPath(id)}/trips`, { ...window, page, limit: 20, sort }),
  ).then((result) => mapPage(result, mapTrip)),
  overview: (id: string, window: ExplorerWindow = {}) => request<ExplorerOverview>(
    pathWithQuery(`/vehicles/${idPath(id)}/overview`, { ...window }),
  ).then(displayMetrics),
  recalculate: (id: string) => post<{ api_calls: number; cached: boolean }>(`/trips/${idPath(id)}/recalculate`, {}),
};

function matchesToll(row: ReturnType<typeof mapToll>, filters: TollFilters) {
  return (!filters.tripId || row.tripId === filters.tripId) &&
    (!filters.road || filters.road === 'all' || row.road === filters.road) &&
    (!filters.tollType || filters.tollType === 'all' || row.tollType === filters.tollType) &&
    (!filters.detection || filters.detection === 'all' || row.detection === filters.detection) &&
    (!filters.status || filters.status === 'all' || row.status === filters.status) &&
    matchesSearch(filters.search, row.facilityName, row.road, row.vehicleId, row.id);
}

function matchesTrip(row: ReturnType<typeof mapTrip>, filters: TripFilters) {
  return (!filters.status || filters.status === 'all' || row.status === filters.status) &&
    (filters.minCost === undefined || (row.tollCost !== null && row.tollCost >= filters.minCost)) &&
    (filters.maxCost === undefined || (row.tollCost !== null && row.tollCost <= filters.maxCost)) &&
    matchesSearch(filters.search, row.id, row.vehicleId, row.originName, row.destinationName);
}

function tripQuery(filters: TripFilters) {
  const status = filters.status === 'processing_failed' ? 'failed' : filters.status === 'all' ? undefined : filters.status;
  return { ...scopeQuery(filters), status, charged: filters.charged, bookmarked: filters.bookmarked, sort: filters.sortDir };
}

async function getVehicles(scope: Scope) {
  const [vehicles, trips] = await Promise.all([readVehicles(scope), readTrips(scope)]);
  const byVehicle = groupBy(trips.map(mapTrip), (trip) => trip.vehicleId);
  return vehicles.map((vehicle) => mapVehicle(vehicle, byVehicle.get(vehicle.vehicle_id) ?? []));
}

async function trends(filters: TrendFilters) {
  const scope = { from: filters.from, to: filters.to, vehicleId: filters.vehicleId };
  const [summary, tripRows] = await Promise.all([readSummary(scope), readTrips(scope)]);
  const granularity = filters.granularity ?? 'day';
  const trips = tripRows.map(mapTrip).filter((trip) => trip.startTime && trip.status !== 'processing_failed');
  const buckets = groupBy(trips, (trip) => bucketStartKey(toDateKey(trip.startTime), granularity));
  const dates = [...buckets.keys()].sort();
  const from = filters.from ?? dates[0];
  const to = filters.to ?? dates.at(-1);
  if (!from || !to) return [];
  const costs = groupBy(summary.daily_cost_trend, (row) => bucketStartKey(row.date, granularity));
  const currencies = [...new Set(summary.daily_cost_trend.map((row) => displayCurrency(row.currency)))];
  return enumerateBucketKeys(from, to, granularity).flatMap((bucket) => {
    const rows = buckets.get(bucket) ?? [];
    const bucketCosts = totalCosts(costs.get(bucket) ?? []).costs;
    return (currencies.length ? currencies : [undefined]).map((currency) => ({
      bucket, currency, tripCount: rows.length,
      tollCount: rows.reduce((sum, trip) => sum + (trip.tollCount ?? 0), 0),
      tollExpense: bucketCosts.find((row) => row.currency === currency)?.cost ?? 0,
    }));
  });
}

async function expensiveRoads(scope: Scope) {
  const tolls = (await readTolls(scope)).map(mapToll);
  return [...groupBy(tolls, (toll) => toll.currency ?? undefined)].flatMap(([currency, rows]) => {
    const spend = tollCosts(rows).total ?? 0;
    return [...groupBy(rows, (row) => row.road)].map(([road, crossings]) => {
      const cost = tollCosts(crossings).total ?? 0;
      return {
        road, currency, totalCost: cost, crossings: crossings.length, averageCost: cost / crossings.length,
        shareOfSpend: spend ? (cost / spend) * 100 : 0,
        facilities: [...new Set(crossings.map((row) => row.facilityName))],
      };
    }).sort((a, b) => b.totalCost - a.totalCost);
  });
}

async function unsupported(): Promise<never> {
  throw new Error('This action is only available with demo data.');
}

export async function getFleetHeadlines(
  scope: DateFilters,
  options: { signal?: AbortSignal; baseUrl?: string } = {},
): Promise<FleetSummary> {
  const summary = await request<ApiHeadlines>(pathWithQuery('/summary/headlines', {
    ...scopeQuery(scope), high_cost_cad: HIGH_COST_TOLL_USD / displayAmount(1, 'CAD'),
  }), { priority: 'high', signal: options.signal }, options.baseUrl);
  const price = displayPrice(summary.total_toll_cost, summary.currency, summary.totals_by_currency);
  return {
    tollTrips: summary.toll_trips,
    totalVehicles: summary.total_vehicles,
    totalTrips: summary.total_trips,
    totalDistanceKm: summary.total_distance_km,
    totalTolls: summary.total_tolls,
    totalTollExpense: price.cost,
    currency: price.currency,
    costs: price.costs,
    highCostTolls: summary.high_cost_tolls,
    flaggedTrips: summary.failed_trips,
  };
}

export const httpApi: TollTallyAPI = {
  getSummary: getFleetHeadlines,
  getLatestReportingDate: () => request<{ latest_date: string | null }>('/summary/latest-date')
    .then((summary) => summary.latest_date),
  getTollTrends: trends,
  async getTollFrequency(scope) {
    const tolls = await readTolls(scope);
    const grouped = groupBy(tolls.filter((row) => row.date || row.timestamp), (row) => row.date ?? toDateKey(row.timestamp!));
    return [...grouped].sort(([a], [b]) => a.localeCompare(b)).map(([date, rows]) => ({ date, tollCount: rows.length }));
  },
  async getExpenseDistribution(scope) {
    const [vehicles, tolls] = await Promise.all([readVehicles(scope), readTolls(scope)]);
    const axlesByVehicle = new Map(vehicles.map((vehicle) => [vehicle.vehicle_id, vehicle.axle_count]));
    return [...groupBy(tolls, (toll) => toll.currency ? displayCurrency(toll.currency) : undefined)].flatMap(([currency, rows]) =>
      [...groupBy(rows, (row) => axlesByVehicle.get(row.vehicle_id) ?? null)].map(([axles, group]) => ({
        axles, currency, label: axles === null ? 'Unknown axles' : `${axles} axles`,
        tollCount: group.length, tollExpense: tollCosts(group.map(mapToll)).total ?? 0,
      })),
    );
  },
  async getVehicleRanking(scope) {
    const [summary, vehicles, configurations] = await Promise.all([readSummary(scope), readVehicles(scope), getVehicleConfiguration()]);
    const byId = new Map(vehicles.map((row) => [row.vehicle_id, row]));
    const names = new Map(configurations.map((vehicle) => [vehicle.id, vehicle.name]));
    return [...groupBy(summary.cost_by_vehicle, (row) => row.currency)].flatMap(([currency, rows]) =>
      rows.sort((a, b) => b.cost - a.cost).slice(0, scope.limit ?? 8).map((row) => {
        const vehicle = byId.get(row.vehicle_id);
        return {
          vehicleId: row.vehicle_id, name: names.get(row.vehicle_id) ?? `Truck ending ${row.vehicle_id.slice(-4)}`,
          trips: vehicle?.trip_count ?? 0, tollExpense: row.cost, currency,
        };
      }),
    );
  },
  async getFacilityActivity(scope) {
    const facilities: FacilityActivity[] = [];
    for (const [facilityId, rows] of groupBy((await readTolls(scope)).map(mapToll), (row) => row.facilityId)) {
      const row = rows.find((item) => item.lat !== null && item.lng !== null);
      if (row?.lat != null && row.lng != null) {
        facilities.push({
          facilityId, name: row.facilityName, road: row.road, lat: row.lat, lng: row.lng,
          tollCount: rows.length, tollExpense: tollCosts(rows).total ?? 0,
        });
      }
    }
    return facilities;
  },
  async getHourlyCosts(scope) {
    const tolls = (await readTolls(scope)).map(mapToll);
    const byHour = groupBy(tolls.filter((row) => row.timestamp), (row) => new Date(row.timestamp!).getUTCHours());
    return Array.from({ length: 24 }, (_, hour) => {
      const rows = byHour.get(hour) ?? [];
      const costs = tollCosts(rows);
      return { hour, tollCount: rows.length, totalCost: costs.total ?? 0, costs: costs.costs };
    });
  },

  async getVehicles(filters = {}) {
    const vehicles = await getVehicles(filters);
    return vehicles.filter((vehicle) => {
      return matchesSearch(filters.search, vehicle.name, vehicle.id, vehicle.licensePlate, vehicle.vin) &&
        (!filters.vehicleType || filters.vehicleType === 'all' || vehicle.vehicleType === filters.vehicleType) &&
        (!filters.status || filters.status === 'all' || vehicle.active === (filters.status === 'active'));
    });
  },
  async getVehicle(id, filters = {}) {
    const scope = { ...filters, vehicleId: id };
    const tripPath = `/vehicles/${idPath(id)}/trips`;
    const [vehicle, rows, trend, topRoads, summary] = await Promise.all([
      request<ApiVehicle>(pathWithQuery(`/vehicles/${idPath(id)}`, scopeQuery(filters))),
      allPages<ApiTrip>(tripPath, scopeQuery(filters)), trends(scope), expensiveRoads(scope), readSummary(scope),
    ]);
    const trips = rows.map(mapTrip);
    return { ...mapVehicle(vehicle, trips), pricingScenarios: summary.pricing_scenarios, recentTrips: trips.slice(0, 5), trend, topRoads, gpsHealth: mapGpsHealth(vehicle, trips) };
  },
  createVehicle: unsupported, updateVehicle: unsupported, setVehicleStatus: unsupported, deleteVehicle: unsupported,

  async getTrips(filters = {}) {
    const query = tripQuery(filters);
    if (query.status === 'flagged') return pageRows([], filters);
    const localFilter = filters.search || filters.minCost !== undefined || filters.maxCost !== undefined || (filters.sortBy && filters.sortBy !== 'startTime');
    if (localFilter) {
      const rows = (await allPages<ApiTrip>('/trips', query)).map(mapTrip).filter((row) => matchesTrip(row, filters));
      return pageRows(sortRows(rows, filters.sortBy ?? 'startTime', filters.sortDir), filters);
    }
    return mapPage(await request<ApiPage<ApiTrip>>(pathWithQuery('/trips', {
      ...query, page: filters.page, limit: filters.pageSize,
    })), mapTrip);
  },
  async getTripSummary(scope = {}) {
    const query = tripQuery(scope);
    const rows = query.status === 'flagged' ? [] : (await allPages<ApiTrip>('/trips', query)).map(mapTrip).filter((row) => matchesTrip(row, scope));
    const { total, currency, costs } = totalCosts(rows.flatMap(tripCosts));
    const hasKnownPrice = costs.length > 0 || rows.some((row) => row.status === 'completed' && row.tollCount === 0);
    return {
      totalTrips: rows.length, totalDistanceKm: rows.reduce((sum, row) => sum + row.distanceKm, 0),
      totalTollCost: hasKnownPrice ? total : null, currency, costs,
      flaggedTrips: rows.filter((row) => row.status === 'processing_failed').length,
    };
  },
  getTrip: (id) => request<ApiTrip>(`/trips/${idPath(id)}`).then(mapTripDetail),
  setTripBookmark: (id, bookmarked) => request(`/trips/${idPath(id)}/bookmark`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bookmarked }),
  }),
  async getFlaggedTrips(scope = {}) {
    return (await httpApi.getTrips({ ...scope, status: 'processing_failed', pageSize: 5 })).items;
  },
  resolveFlaggedTrip: unsupported,

  async getTolls(filters = {}) {
    const localFilter = filters.tripId || (filters.road && filters.road !== 'all') || filters.search ||
      (filters.tollType && filters.tollType !== 'all') || (filters.status && filters.status !== 'all') ||
      (filters.detection && filters.detection !== 'all') || filters.sortBy === 'calculatedToll';
    if (localFilter) {
      const rows = (await readTolls(filters)).map(mapToll).filter((row) => matchesToll(row, filters));
      return pageRows(sortRows(rows, filters.sortBy ?? 'timestamp', filters.sortDir), filters);
    }
    return mapPage(await request<ApiPage<ApiToll>>(pathWithQuery('/tolls', {
      ...scopeQuery(filters), page: filters.page, limit: filters.pageSize, sort: filters.sortDir,
    })), mapToll);
  },
  async getTollSummary(filters = {}) {
    const tolls = (await readTolls(filters)).map(mapToll).filter((row) => matchesToll(row, filters));
    const { total, currency, costs } = tollCosts(tolls);
    const priced = tolls.flatMap((row) => row.calculatedToll === null ? [] : [row.calculatedToll]);
    return {
      totalTolls: tolls.length, totalTollExpense: total, currency, costs,
      averageToll: total === null ? null : priced.length ? total / priced.length : 0,
      highestToll: total === null ? null : priced.reduce((highest, amount) => Math.max(highest, amount), 0),
      gpsTolls: tolls.filter((row) => row.detection === 'GPS').length,
      uncertainTolls: tolls.filter((row) => row.status === 'uncertain').length,
      barrierTolls: tolls.filter((row) => row.tollType === 'barrier').length,
      ticketTolls: tolls.filter((row) => row.tollType === 'ticket').length,
    };
  },
  getToll: (id) => request<ApiToll>(`/tolls/${idPath(id)}`).then(mapToll),

  getImportStatus: () => allPages<ApiImport>('/import/reports', { sort: 'desc' }).then((rows) => rows.map((row) => mapImport(row))),
  importVehicles: (file, onProgress) => upload('vehicles', file, onProgress),
  importGps: (file, onProgress) => upload('gps', file, onProgress),
  processTrips: unsupported, processTolls: unsupported,

  getExpensiveRoads: expensiveRoads,
  async getGpsHealth(scope = {}) {
    const [vehicles, trips] = await Promise.all([readVehicles(scope), readTrips(scope)]);
    const byVehicle = groupBy(trips.map(mapTrip), (trip) => trip.vehicleId);
    return vehicles.map((vehicle) => mapGpsHealth(vehicle, byVehicle.get(vehicle.vehicle_id) ?? []));
  },
  async getCostPerKm(scope = {}) {
    return (await getVehicles(scope)).filter((vehicle) => vehicle.totalDistanceKm > 0).map((vehicle) => ({
      vehicleId: vehicle.id, name: vehicle.name, distanceKm: vehicle.totalDistanceKm, tollExpense: vehicle.tollExpense,
      costPerKm: vehicle.costPerKm, costs: vehicle.costs, currency: vehicle.currency, trips: vehicle.totalTrips,
    }));
  },
  getRecurringRoutes: unsupported, getSavingsOpportunities: unsupported,

  async getDailyVehicleSummary(scope) {
    const rows = (await readTrips(scope)).map(mapTrip).filter((trip) => trip.startTime && trip.status === 'completed');
    const entries = rows.flatMap((trip) => {
      const costs = tripCosts(trip);
      return (costs.length ? costs : [{ currency: null, cost: 0, toll_count: 0 }]).map((cost) => ({
        vehicleId: trip.vehicleId, date: toDateKey(trip.startTime),
        currency: cost.currency, cost: cost.cost, tollCount: cost.toll_count ?? (trip.currency === cost.currency ? trip.tollCount ?? 0 : 0),
      }));
    });
    const groups = groupBy(entries, (row) => JSON.stringify([row.vehicleId, row.date, row.currency]));
    return [...groups.values()].map((group) => ({
      vehicleId: group[0].vehicleId, date: group[0].date, currency: group[0].currency,
      trips: group.length, tollCount: group.reduce((sum, row) => sum + row.tollCount, 0),
      totalCost: group.reduce((sum, row) => sum + row.cost, 0),
    })).sort((a, b) => a.vehicleId.localeCompare(b.vehicleId) || a.date.localeCompare(b.date) ||
      (a.currency ?? '').localeCompare(b.currency ?? ''));
  },
  exportTrips: (scope = {}) => response(pathWithQuery('/exports/trips', {
    ...scopeQuery(scope), charged: scope.charged, bookmarked: scope.bookmarked,
  })).then((result) => result.blob()),
  exportTolls: (scope = {}) => response(pathWithQuery('/exports/tolls', scopeQuery(scope))).then((result) => result.blob()),
  exportDailySummary: (scope = {}) => response(pathWithQuery('/exports/daily-summary', scopeQuery(scope))).then((result) => result.blob()),

  resetDemoData: unsupported,
};

export interface ProcessingStatus {
  vehicles_processed: number;
  trips_detected: number;
  completed_trips: number;
  pending_trips: number;
  failed_trips: number;
  last_processed_at: string | null;
}

export interface DetectionOptions {
  vehicles: string;
  date?: string;
  from?: string;
  to?: string;
  min_trip_km?: number;
  protected_intervals?: Array<{ vehicle_id: string; start: string; end: string }>;
}

export interface CalculationOptions {
  vehicles: string;
  date?: string;
  from?: string;
  to?: string;
  max_calls?: number;
}

export interface DetectionResult {
  total_trips_detected: number;
  total_trips_saved: number;
  total_inserted: number;
  total_updated: number;
  vehicles: Array<{ vehicle_id: string; status: string; trips_detected: number; trips_saved: number; details?: string; trip_ids?: string[] }>;
}

interface CalculationResult {
  api_calls: number;
  results: Array<{
    trip_id?: string; vehicle_id?: string; date?: string; status: string; cached?: boolean; toll_count?: number;
    details?: string; error?: { code: string; message: string };
  }>;
}

export interface StrategySummary {
  status: string;
  segments: number;
  successful_segments: number;
  failed_segments: number;
  toll_count: number | null;
  toll_cost: number | null;
  currency: string | null;
  errors?: Array<{ segment: number; error: string }>;
}

export interface Day3Analysis {
  vehicle_id: string;
  date: string;
  cached: boolean;
  detected_trips: number;
  day2_source: string;
  api_calls: number;
  modes: Record<'whole_day' | 'day2' | 'thirty_min', { summary: StrategySummary; segments: unknown[] }>;
  daily_comparison: Record<'day2_minus_whole_day' | 'thirty_min_minus_whole_day', {
    status: string; toll_count_difference: number | null; toll_cost_difference: number | null;
  }>;
  reasons?: string[];
  quality?: unknown;
  ticket_evidence?: unknown;
  comparison?: unknown;
  dashboard_comparison?: unknown;
  disclaimer?: string;
}

export interface TollJob {
  id: string;
  status: 'queued' | 'running' | 'completed' | 'completed_with_errors' | 'failed';
  vehicles: string;
  total: number;
  processed: number;
  failed: number;
  tolls_saved?: number;
  phase?: 'checking_boundaries' | 'pricing_trips' | null;
  reason?: string | null;
  vehicle_total?: number | null;
  vehicles_checked?: number | null;
  from?: string | null;
  to?: string | null;
}

export const backendOperations = {
  startTollJob: (vehicles: string, range?: { from?: string; to?: string }) =>
    post<{ id: string }>('/processing/jobs', { vehicles, ...range }),
  getTollJobs: () => request<TollJob[]>('/processing/jobs'),
  openTollJobEvents: () => new EventSource(`${BASE_URL}/processing/jobs/events`),
  openImportEvents: () => new EventSource(`${BASE_URL}/import/events`),
  downloadTollJob: (id: string) => response('/processing/jobs/' + encodeURIComponent(id) + '/report').then((r) => r.blob()),
  downloadImportReport: (id: string) => response('/imports/' + encodeURIComponent(id) + '/report').then((r) => r.blob()),
  importServerFile: (kind: ImportKind, data: { file_path: string; batch_size?: number; vehicle_id?: string }) =>
    post<ApiImport>(`/import/${kind}`, data).then((report): ImportResult => ({ job: mapImport(report) })),
  getProcessingStatus: () => request<ProcessingStatus>('/processing/status'),
  detectTrips: (data: DetectionOptions) => post<DetectionResult>('/trips/detect', data),
  calculateTolls: (data: CalculationOptions) => post<CalculationResult>('/tolls/process', data),
  calculateLegacy: (data: CalculationOptions) => post<CalculationResult>('/tollguru/calculate', data),
  analyze: (vehicle: string, date?: string, retry?: boolean) =>
    request<Day3Analysis>(pathWithQuery('/day3/analyze', { vehicle, date, retry: retry || undefined })),
};
