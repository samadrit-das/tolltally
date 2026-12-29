import { displayAmount, displayCurrency, displayPrice, displayRanges } from '@/lib/display-costs';
import type { CurrencyTotal, GpsHealthReport, ImportJob, ImportState, PageResult, PricingField, PricingScenarios, TollTransaction, Trip, TripDetails, VehicleSummary } from '@/types';

type Position = [number, number];

export interface ApiPage<T> {
  items: T[];
  page: number;
  limit: number;
  total: number;
}

export interface ApiSummary {
  priced_trip_count?: number;
  pricing_scenarios?: PricingScenarios;
  incomplete_pricing_trips?: number;
  total_toll_cost: number | null;
  currency: string | null;
  totals_by_currency: CurrencyTotal[];
  cost_by_vehicle: Array<CurrencyTotal & { vehicle_id: string }>;
  daily_cost_trend: Array<CurrencyTotal & { date: string }>;
  total_trips: number;
  total_tolls: number;
  total_vehicles: number;
}

export type ApiHeadlines = Pick<ApiSummary, 'total_trips' | 'total_tolls' | 'total_vehicles' |
  'total_toll_cost' | 'currency' | 'totals_by_currency'> & {
  total_distance_km: number;
  toll_trips: number;
  failed_trips: number;
  high_cost_tolls: number;
};

export interface ApiVehicle {
  vehicle_id: string;
  name?: string;
  vehicle_name?: string;
  vehicle_type?: string | null;
  axle_count?: number | null;
  size_class?: string | null;
  length_ft?: number | null;
  license_plate?: string | null;
  vin?: string | null;
  transponder_id?: string | null;
  active?: boolean;
  created_at?: string;
  trip_count: number;
  toll_count: number;
  total_toll_cost: number | null;
  currency: string | null;
  totals_by_currency: CurrencyTotal[];
  latest_gps_timestamp?: string | null;
}

interface ApiQuality {
  invalid_points?: number;
  invalid_coordinates?: number;
  invalid_records?: number;
  exact_duplicates?: number;
  same_time_conflicts?: number;
  out_of_order_dropped?: number;
  isolated_spikes?: number;
  duplicate_points?: number;
  gap_count?: number;
  max_gap_minutes?: number;
}

export interface ApiTrip extends Partial<Record<PricingField, number | null>> {
  trip_id: string;
  vehicle_id: string;
  trip_number?: number;
  bookmarked?: boolean;
  ticket_split_status?: Trip['ticketSplitStatus'];
  ticket_split_note?: string | null;
  toll_pricing_stale?: boolean;
  priced_vehicle_type?: string | null;
  tollguru_type?: string | null;
  toll_price_range?: Trip['priceRange'];
  toll_charge_ranges?: Trip['tollChargeRanges'];
  status: 'completed' | 'detected' | 'failed';
  start_time?: string | null;
  end_time?: string | null;
  start?: string;
  end?: string;
  duration_seconds?: number;
  distance_km: number;
  toll_count?: number | null;
  toll_cost?: number | null;
  currency?: string | null;
  cost_by_currency?: CurrencyTotal[];
  gps_quality?: ApiQuality | null;
  route_geometry?: { type: 'LineString'; coordinates: Position[] } | null;
  start_coordinates?: Position | null;
  end_coordinates?: Position | null;
  origin_name?: string;
  destination_name?: string;
  tolls?: ApiToll[];
  error?: string | { message?: string } | null;
  warnings?: Array<string | { type?: string; start?: string; end?: string; gap_minutes?: number }>;
}

export interface ApiToll {
  toll_id: string;
  trip_id: string;
  vehicle_id: string;
  provider_id?: string | number | null;
  toll_name?: string | null;
  road?: string | null;
  toll_type?: TollTransaction['tollType'];
  timestamp?: string | null;
  date?: string | null;
  charge: number | null;
  currency: string | null;
  charge_basis?: string | null;
  payment_rates?: Record<string, number>;
  coordinates?: Position | null;
  entry_coordinates?: Position | null;
  exit_coordinates?: Position | null;
  entry_name?: string | null;
  exit_name?: string | null;
  entry_time?: string | null;
  exit_time?: string | null;
}

export interface ApiImport {
  trips_detected?: number;
  trips_inserted?: number;
  trips_updated?: number;
  trips_saved?: number;
  report_id?: string;
  import_id?: string;
  import_type: 'vehicles' | 'gps';
  file?: string;
  file_path?: string;
  status: ImportState;
  started_at: string;
  completed_at?: string | null;
  total_records?: number;
  processed?: number;
  inserted?: number;
  updated?: number;
  already_present?: number;
  rejected?: number;
  duplicates?: number;
  write_errors?: number;
  preprocessing_report?: { issues?: Record<string, unknown> } | null;
  error?: string | null;
}

export function mapPage<T, U>(data: ApiPage<T>, map: (item: T) => U): PageResult<U> {
  return {
    items: data.items.map(map), total: data.total, page: data.page, pageSize: data.limit,
    pageCount: Math.ceil(data.total / data.limit),
  };
}

function positionLabel(point: Position | null | undefined, fallback: string) {
  return point ? `${point[1].toFixed(4)}, ${point[0].toFixed(4)}` : fallback;
}

export function mapTrip(row: ApiTrip): Trip {
  const price = displayPrice(row.toll_cost ?? null, row.currency ?? null, row.cost_by_currency);
  const range = row.toll_price_range;
  const start = row.start_time ?? row.start ?? '';
  const end = row.end_time ?? row.end ?? '';
  const elapsed = (Date.parse(end) - Date.parse(start)) / 1000;
  const quality = row.gps_quality;
  const invalid = quality?.invalid_points ?? ((quality?.invalid_coordinates ?? 0) + (quality?.invalid_records ?? 0));
  const duplicates = quality?.duplicate_points ?? quality?.exact_duplicates ?? 0;
  const gapWarnings = (row.warnings ?? []).flatMap((warning) => typeof warning === 'object' && warning.type === 'gps_gap' ? [warning] : []);
  const gaps = quality?.gap_count ?? gapWarnings.length;
  const fields: PricingField[] = ['minimum_toll_cost', 'maximum_toll_cost', 'express_lane_toll', 'minimum_with_express', 'maximum_with_express'];
  const pricingScenarios: PricingScenarios = {};
  if (row.status === 'completed') {
    for (const field of fields) {
      const cost = row[field];
      if (cost == null || (!row.currency && cost !== 0)) continue;
      pricingScenarios[field] = { totals_by_currency: row.currency ? [{ currency: row.currency, cost }] : [], known_trips: 1, unknown_trips: 0 };
    }
  }
  return {
    id: row.trip_id, vehicleId: row.vehicle_id,
    pricingScenarios,
    tripNumber: row.trip_number,
    bookmarked: row.bookmarked ?? false,
    ticketSplitStatus: row.ticket_split_status,
    ticketSplitNote: row.ticket_split_note,
    pricingStale: row.toll_pricing_stale,
    pricedVehicleType: row.priced_vehicle_type ?? row.tollguru_type,
    priceRange: row.status === 'completed' && range ? displayRanges([range])[0] : null,
    tollChargeRanges: row.toll_charge_ranges && displayRanges(row.toll_charge_ranges),
    startTime: start, endTime: end,
    originName: row.origin_name?.trim() || positionLabel(row.start_coordinates, 'Unknown origin'),
    destinationName: row.destination_name?.trim() || positionLabel(row.end_coordinates, 'Unknown destination'),
    durationMinutes: (row.duration_seconds ?? (Number.isFinite(elapsed) ? Math.max(0, elapsed) : 0)) / 60,
    distanceKm: row.distance_km ?? 0,
    tollCount: row.status === 'completed' ? row.toll_count ?? null : null,
    tollCost: row.status === 'completed' ? price.cost : null,
    currency: row.status === 'completed' ? price.currency : null,
    costs: row.status === 'completed' ? price.costs : undefined,
    status: row.status === 'failed' ? 'processing_failed' : row.status,
    gpsQuality: invalid || gaps || duplicates || quality?.same_time_conflicts || quality?.out_of_order_dropped || quality?.isolated_spikes ? 'fair' : quality ? 'good' : 'unknown',
    invalidPoints: invalid, duplicatePoints: duplicates, gapCount: gaps,
    maxGapMinutes: quality?.max_gap_minutes ?? Math.max(0, ...gapWarnings.map((warning) => warning.gap_minutes ?? 0)),
    lastValidFixAt: end,
    flagReason: typeof row.error === 'string' ? row.error : row.error?.message ?? null,
  };
}

export function mapToll(row: ApiToll): TollTransaction {
  const point = row.coordinates ?? row.exit_coordinates ?? row.entry_coordinates;
  const facilityName = row.toll_name ?? row.exit_name ?? row.entry_name ?? 'Unnamed toll';
  return {
    id: row.toll_id, tripId: row.trip_id, vehicleId: row.vehicle_id,
    facilityId: String(row.provider_id ?? JSON.stringify([row.road, facilityName, point])),
    facilityName, road: row.road ?? 'Unknown road', tollType: row.toll_type ?? 'unknown',
    detection: null, entryName: row.entry_name ?? '—', exitName: row.exit_name ?? '—',
    entryTime: row.entry_time, exitTime: row.exit_time, timestamp: row.timestamp ?? row.exit_time ?? row.entry_time ?? null,
    entryLocation: row.entry_coordinates ? { lng: row.entry_coordinates[0], lat: row.entry_coordinates[1] } : undefined,
    exitLocation: row.exit_coordinates ? { lng: row.exit_coordinates[0], lat: row.exit_coordinates[1] } : undefined,
    calculatedToll: row.charge != null && row.currency ? displayAmount(row.charge, row.currency) : null,
    currency: row.currency ? displayCurrency(row.currency) : null, status: row.charge == null ? 'uncertain' : 'calculated',
    chargeBasis: row.charge_basis, rates: {}, paymentRates: row.payment_rates && Object.fromEntries(
      Object.entries(row.payment_rates).map(([key, amount]) => [key, row.currency ? displayAmount(amount, row.currency) : amount]),
    ),
    lng: point?.[0] ?? null, lat: point?.[1] ?? null,
  };
}

export function mapTripDetail(row: ApiTrip): TripDetails {
  const trip = mapTrip(row);
  return {
    ...trip,
    route: (row.route_geometry?.coordinates ?? []).map(([lng, lat]) => ({
      lat, lng, timestamp: '', afterGap: false,
    })),
    gaps: [], tolls: (row.tolls ?? []).map(mapToll),
    warnings: (row.warnings ?? []).flatMap((warning) => {
      if (typeof warning === 'string') return [warning];
      return warning.type === 'gps_gap' ? [`GPS gap of ${warning.gap_minutes ?? 'unknown'} minutes${warning.start ? ` from ${warning.start}` : ''}`] : [];
    }),
  };
}

export function mapVehicle(row: ApiVehicle, trips: Trip[]): VehicleSummary {
  const price = displayPrice(row.total_toll_cost, row.currency, row.totals_by_currency);
  const distance = trips.reduce((sum, trip) => sum + trip.distanceKm, 0);
  return {
    id: row.vehicle_id, name: row.name ?? row.vehicle_name ?? row.vehicle_id,
    vehicleType: row.vehicle_type ?? null, axles: row.axle_count ?? null,
    sizeClass: row.size_class ?? null, lengthFt: row.length_ft ?? null,
    licensePlate: row.license_plate ?? null, vin: row.vin ?? null, transponderId: row.transponder_id ?? null,
    active: row.active ?? null, origin: 'backend', createdAt: row.created_at ?? '',
    totalTrips: row.trip_count, totalDistanceKm: distance, tollCount: row.toll_count,
    tollExpense: price.cost, currency: price.currency, costs: price.costs,
    costPerKm: distance > 0 && price.cost !== null ? price.cost / distance : null,
    lastTripAt: trips[0]?.startTime ?? null, canDelete: false,
  };
}

export function mapGpsHealth(vehicle: ApiVehicle, trips: Trip[]): GpsHealthReport {
  const affected = trips.filter((trip) => trip.invalidPoints || trip.duplicatePoints || trip.gapCount);
  const checked = trips.some((trip) => trip.gpsQuality !== 'unknown');
  const counts = affected.reduce((sum, trip) => ({
    invalidPoints: sum.invalidPoints + trip.invalidPoints,
    duplicatePoints: sum.duplicatePoints + trip.duplicatePoints,
    gapCount: sum.gapCount + trip.gapCount,
    maxGapMinutes: Math.max(sum.maxGapMinutes, trip.maxGapMinutes),
  }), { invalidPoints: 0, duplicatePoints: 0, gapCount: 0, maxGapMinutes: 0 });
  return {
    ...counts,
    vehicleId: vehicle.vehicle_id, vehicleName: vehicle.name ?? vehicle.vehicle_name ?? vehicle.vehicle_id,
    status: affected.length ? 'warning' : checked ? 'healthy' : 'unknown',
    issueType: counts.gapCount ? 'GPS gap' : counts.invalidPoints ? 'Invalid coordinates' : counts.duplicatePoints ? 'Duplicate points' : 'None',
    severity: affected.length ? 'medium' : 'none',
    lastAvailableAt: vehicle.latest_gps_timestamp ?? null,
    affectedTripIds: affected.map((trip) => trip.id),
    explanation: affected.length ? `GPS issues recorded on ${affected.length} trip(s).` :
      checked ? 'No issues in available trip diagnostics.' : 'Trip GPS diagnostics are unavailable for this period.',
  };
}

export function mapImport(row: ApiImport, fileSizeBytes: number | null = null): ImportJob {
  const id = row.report_id ?? row.import_id ?? `${row.import_type}-${row.started_at}`;
  const issues: Array<Pick<ImportJob['issues'][number], 'message' | 'line' | 'severity'>> = [];
  if (row.error) issues.push({ message: row.error, line: null, severity: 'error' });
  if (row.write_errors) issues.push({ message: `${row.write_errors} write error(s)`, line: null, severity: 'error' });
  for (const [name, value] of Object.entries(row.preprocessing_report?.issues ?? {})) {
    const label = name.replaceAll('_', ' ');
    if (typeof value === 'number' && value > 0) issues.push({ message: `${label} (${value})`, line: null, severity: 'warning' });
    if (!Array.isArray(value)) continue;
    for (const sample of value) {
      const detail = sample?.issues ?? sample?.reason ?? sample?.message;
      const text = Array.isArray(detail) ? detail.join(', ') : typeof detail === 'string' ? detail : null;
      const line = sample?.line ?? sample?.line_number ?? sample?.row_number;
      issues.push({
        message: text ? `${label}: ${text}` : label,
        line: typeof line === 'number' ? line : null,
        severity: 'warning',
      });
    }
  }
  return {
    id, kind: row.import_type, fileName: row.file ?? row.file_path ?? 'Import', fileSizeBytes,
    state: row.status, storedCounts: {
      inserted: row.inserted, updated: row.updated, alreadyPresent: row.already_present, writeErrors: row.write_errors,
      tripsDetected: row.trips_detected, tripsInserted: row.trips_inserted, tripsUpdated: row.trips_updated,
    },
    startedAt: row.started_at, finishedAt: row.completed_at ?? null, isDemo: false,
    counts: {
      totalRecords: row.total_records ?? row.processed ?? 0,
      validRecords: row.processed ?? ((row.inserted ?? 0) + (row.updated ?? 0) + (row.already_present ?? 0)),
      duplicateRecords: row.duplicates ?? 0, invalidRecords: row.rejected ?? 0,
      vehiclesProcessed: 0, tripsCreated: row.trips_saved ?? 0, tollsGenerated: 0,
      failedJobs: row.status === 'failed' ? 1 : 0,
    },
    issues: issues.map((issue, index) => ({ id: `${id}-${index}`, ...issue })),
  };
}
