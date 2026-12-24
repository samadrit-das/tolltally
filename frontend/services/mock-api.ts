import { buildMockDataset, type MockDataset, type MockToll, type TripRecord } from '@/data/mock-data';
import {
  AXLE_OPTIONS,
  DATA_END,
  DATA_START,
  HIGH_COST_TOLL_USD,
  LENGTH_FT,
  PIPELINE_STEPS,
  SIZE_CLASS,
  VEHICLE_TYPES,
} from '@/lib/constants';
import { csvBlob } from '@/lib/csv';
import { bucketStartKey, enumerateBucketKeys, isDateInRange, toDateKey, utcHourOf } from '@/lib/dates';
import { clearDemoState, emptyDemoState, loadDemoState, saveDemoState, type DemoState } from '@/lib/demo-storage';
import { formatCurrency } from '@/lib/format';
import { roundKm, roundMoney, sumMoney } from '@/lib/money';
import type {
  AxleCount,
  DateFilters,
  DailyVehicleSummary,
  ExpenseSlice,
  FacilityActivity,
  FleetSummary,
  FrequencyPoint,
  GpsHealthReport,
  GpsIssueType,
  HourlyCost,
  ImportIssue,
  ImportJob,
  ImportResult,
  PageResult,
  ProgressCallback,
  RecurringRoute,
  ReportFilters,
  RoadExpense,
  RoadFilters,
  SavingsOpportunity,
  SortDirection,
  Trip,
  TripDetails,
  TripFilters,
  TripSortKey,
  TripSummary,
  TollFilters,
  TollSummary,
  TrendFilters,
  TrendGranularity,
  TrendPoint,
  Vehicle,
  VehicleDetails,
  VehicleEfficiency,
  VehicleFilters,
  VehicleInput,
  VehicleRanking,
  VehicleSummary,
  VehicleType,
} from '@/types';
import type { TollTallyAPI } from './contract';

const READ_LATENCY_MS = 140;
const WRITE_LATENCY_MS = 360;
const PIPELINE_STEP_MS = 150;
const ROUTE_CONFIDENCE_STRONG = 8;
const ROUTE_CONFIDENCE_LIMITED = 3;
const TRIP_PAGE_SIZE = 15;

type Scope = DateFilters & { vehicleId?: string };

interface Snapshot {
  vehicles: Vehicle[];
  vehicleById: Map<string, Vehicle>;
  trips: TripRecord[];
  tripById: Map<string, TripRecord>;
  tolls: MockToll[];
}

interface Bucket {
  tripCount: number;
  tollCount: number;
  cents: number;
}

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const cents = (amount: number) => Math.round(amount * 100);
const fromCents = (value: number) => value / 100;
const pad = (value: number, length: number) => String(value).padStart(length, '0');

let baseData: MockDataset | null = null;
function base(): MockDataset {
  baseData ??= buildMockDataset();
  return baseData;
}

let demoState: DemoState | null = null;
function demo(): DemoState {
  demoState ??= loadDemoState();
  return demoState;
}
function persistDemo(): void {
  saveDemoState(demo());
}

/** Applies persisted demo changes (edits, created vehicles, resolved flags) over the seeded dataset. */
function snapshot(): Snapshot {
  const { createdVehicles, vehicleEdits, resolvedTripIds, bookmarkedTripIds } = demo();
  const resolved = new Set(resolvedTripIds);
  const bookmarked = new Set(bookmarkedTripIds);
  const vehicles = [...base().vehicles, ...createdVehicles].map((vehicle) => ({
    ...vehicle,
    ...vehicleEdits[vehicle.id],
  }));
  const trips = base().trips.map((trip): TripRecord => ({
    ...trip,
    ...(resolved.has(trip.id) && trip.status === 'flagged' ? { status: 'completed', flagReason: null } : {}),
    bookmarked: bookmarked.has(trip.id),
  }));
  const tolls = base().tolls.map((toll): MockToll =>
    resolved.has(toll.tripId) && toll.status === 'uncertain' ? { ...toll, status: 'calculated' } : toll,
  );
  return {
    vehicles,
    vehicleById: new Map(vehicles.map((vehicle) => [vehicle.id, vehicle])),
    trips,
    tripById: new Map(trips.map((trip) => [trip.id, trip])),
    tolls,
  };
}

function scopedTrips(s: Snapshot, scope: Scope): TripRecord[] {
  return s.trips.filter(
    (trip) =>
      isDateInRange(toDateKey(trip.startTime), scope) && (!scope.vehicleId || trip.vehicleId === scope.vehicleId),
  );
}

/** Toll dates follow their trip's start day so toll totals always match trip totals. */
function scopedTolls(s: Snapshot, scope: Scope): MockToll[] {
  return s.tolls.filter((toll) => {
    const trip = s.tripById.get(toll.tripId);
    return (
      !!trip &&
      isDateInRange(toDateKey(trip.startTime), scope) &&
      (!scope.vehicleId || toll.vehicleId === scope.vehicleId)
    );
  });
}

function stripRoute({ route: _route, gaps: _gaps, ...trip }: TripRecord): Trip {
  return trip;
}

function sortByNumber<T>(rows: T[], value: (row: T) => number, direction: SortDirection = 'desc'): T[] {
  const factor = direction === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => (value(a) - value(b)) * factor);
}

function paginate<T>(rows: T[], page = 1, pageSize = TRIP_PAGE_SIZE): PageResult<T> {
  const size = Math.max(1, pageSize);
  const pageCount = Math.max(1, Math.ceil(rows.length / size));
  const current = Math.min(Math.max(1, page), pageCount);
  return {
    items: rows.slice((current - 1) * size, current * size),
    total: rows.length,
    page: current,
    pageSize: size,
    pageCount,
  };
}

function matchesSearch(search: string | undefined, fields: string[]): boolean {
  const query = search?.trim().toLowerCase();
  if (!query) return true;
  return fields.some((field) => field.toLowerCase().includes(query));
}

const TRIP_SORT: Record<TripSortKey, (trip: TripRecord) => number> = {
  startTime: (trip) => Date.parse(trip.startTime),
  tollCost: (trip) => trip.tollCost,
  distanceKm: (trip) => trip.distanceKm,
  durationMinutes: (trip) => trip.durationMinutes,
};

function filterTrips(s: Snapshot, filters: TripFilters): TripRecord[] {
  return scopedTrips(s, filters).filter((trip) => {
    if (filters.charged && (trip.status !== 'completed' || trip.tollCost <= 0)) return false;
    if (filters.bookmarked && !trip.bookmarked) return false;
    if (filters.status && filters.status !== 'all' && trip.status !== filters.status) return false;
    if (filters.minCost !== undefined && trip.tollCost < filters.minCost) return false;
    if (filters.maxCost !== undefined && trip.tollCost > filters.maxCost) return false;
    return matchesSearch(filters.search, [
      trip.id,
      trip.vehicleId,
      s.vehicleById.get(trip.vehicleId)?.name ?? '',
      trip.originName,
      trip.destinationName,
    ]);
  });
}

function filterTolls(s: Snapshot, filters: TollFilters): MockToll[] {
  return scopedTolls(s, filters).filter((toll) => {
    if (filters.tripId && toll.tripId !== filters.tripId) return false;
    if (filters.road && toll.road !== filters.road) return false;
    if (filters.tollType && filters.tollType !== 'all' && toll.tollType !== filters.tollType) return false;
    if (filters.detection && filters.detection !== 'all' && toll.detection !== filters.detection) return false;
    if (filters.status && filters.status !== 'all' && toll.status !== filters.status) return false;
    return matchesSearch(filters.search, [
      toll.id,
      toll.tripId,
      toll.vehicleId,
      toll.facilityName,
      toll.road,
      toll.entryName,
      toll.exitName,
    ]);
  });
}

function nextVehicleId(s: Snapshot): string {
  const highest = s.vehicles.reduce((max, vehicle) => Math.max(max, Number(vehicle.id.replace('TRK-', ''))), 100);
  return `TRK-${highest + 1}`;
}

function summarizeVehicle(s: Snapshot, vehicle: Vehicle, scope: Scope): Vehicle & VehicleSummary & { tollExpense: number } {
  const trips = scopedTrips(s, { ...scope, vehicleId: vehicle.id });
  const tolls = scopedTolls(s, { ...scope, vehicleId: vehicle.id });
  const distanceKm = roundKm(trips.reduce((sum, trip) => sum + trip.distanceKm, 0));
  const tollExpense = sumMoney(tolls.map((toll) => toll.calculatedToll));
  const lastTripAt = trips.reduce<string | null>(
    (latest, trip) => (!latest || trip.startTime > latest ? trip.startTime : latest),
    null,
  );
  return {
    ...vehicle,
    totalTrips: trips.length,
    totalDistanceKm: distanceKm,
    tollCount: tolls.length,
    tollExpense,
    costPerKm: distanceKm > 0 ? tollExpense / distanceKm : null,
    lastTripAt,
    canDelete: vehicle.origin !== 'seed' && !s.trips.some((trip) => trip.vehicleId === vehicle.id),
  };
}

function roadExpenses(tolls: MockToll[]): RoadExpense[] {
  const groups = new Map<string, { cents: number; crossings: number; facilities: Set<string> }>();
  for (const toll of tolls) {
    const group = groups.get(toll.road) ?? { cents: 0, crossings: 0, facilities: new Set<string>() };
    group.cents += cents(toll.calculatedToll);
    group.crossings += 1;
    group.facilities.add(toll.facilityName);
    groups.set(toll.road, group);
  }
  const totalCents = Array.from(groups.values()).reduce((sum, group) => sum + group.cents, 0);
  const rows: RoadExpense[] = Array.from(groups, ([road, group]) => ({
    road,
    totalCost: fromCents(group.cents),
    crossings: group.crossings,
    averageCost: roundMoney(fromCents(group.cents) / group.crossings),
    shareOfSpend: totalCents ? Math.round((group.cents / totalCents) * 1000) / 10 : 0,
    facilities: Array.from(group.facilities).sort(),
  }));
  return sortByNumber(rows, (row) => row.totalCost);
}

function buildTrend(s: Snapshot, scope: Scope, granularity: TrendGranularity): TrendPoint[] {
  const from = scope.from ?? DATA_START;
  const to = scope.to ?? DATA_END;
  const buckets = new Map<string, Bucket>(
    enumerateBucketKeys(from, to, granularity).map((key): [string, Bucket] => [key, { tripCount: 0, tollCount: 0, cents: 0 }]),
  );

  for (const trip of scopedTrips(s, scope)) {
    const bucket = buckets.get(bucketStartKey(toDateKey(trip.startTime), granularity));
    if (bucket) bucket.tripCount += 1;
  }
  for (const toll of scopedTolls(s, scope)) {
    const trip = s.tripById.get(toll.tripId);
    if (!trip) continue;
    const bucket = buckets.get(bucketStartKey(toDateKey(trip.startTime), granularity));
    if (!bucket) continue;
    bucket.tollCount += 1;
    bucket.cents += cents(toll.calculatedToll);
  }

  return Array.from(buckets, ([bucket, value]) => ({
    bucket,
    tripCount: value.tripCount,
    tollCount: value.tollCount,
    tollExpense: fromCents(value.cents),
  }));
}

function gpsHealthFor(s: Snapshot, vehicle: Vehicle, scope: Scope): GpsHealthReport {
  const trips = scopedTrips(s, { ...scope, vehicleId: vehicle.id });
  const affected = trips.filter((trip) => trip.gapCount > 0 || trip.invalidPoints > 0 || trip.duplicatePoints > 0);
  const gapCount = trips.reduce((sum, trip) => sum + trip.gapCount, 0);
  const maxGapMinutes = trips.reduce((max, trip) => Math.max(max, trip.maxGapMinutes), 0);
  const invalidPoints = trips.reduce((sum, trip) => sum + trip.invalidPoints, 0);
  const duplicatePoints = trips.reduce((sum, trip) => sum + trip.duplicatePoints, 0);

  const worstGapTrip = trips.reduce<TripRecord | null>(
    (worst, trip) => (trip.maxGapMinutes > (worst?.maxGapMinutes ?? 0) ? trip : worst),
    null,
  );
  const latestEnd = trips.reduce<string | null>((latest, trip) => (!latest || trip.endTime > latest ? trip.endTime : latest), null);

  const issueType: GpsIssueType =
    gapCount > 0 ? 'GPS gap' : invalidPoints > 0 ? 'Invalid coordinates' : duplicatePoints > 0 ? 'Duplicate points' : 'None';
  const severity =
    maxGapMinutes >= 30 || invalidPoints >= 4
      ? 'high'
      : maxGapMinutes > 0 || invalidPoints > 0
        ? 'medium'
        : duplicatePoints > 0
          ? 'low'
          : 'none';

  const explanationByIssue: Record<GpsIssueType, string> = {
    None: 'No GPS gaps, invalid coordinates, or duplicate points in the selected period.',
    'GPS gap': `${gapCount} GPS gap(s) across ${affected.length} trip(s); longest ${maxGapMinutes} min. Heuristic signal check, not a confirmed toll loss.`,
    'Invalid coordinates': `${invalidPoints} invalid coordinate point(s) removed. Tolls on affected trips may need review.`,
    'Duplicate points': `${duplicatePoints} duplicate point(s) ignored. Usually harmless, but review repeated bursts.`,
  };

  return {
    vehicleId: vehicle.id,
    vehicleName: vehicle.name,
    status: affected.length ? 'warning' : 'healthy',
    issueType,
    severity,
    lastAvailableAt: maxGapMinutes > 0 && worstGapTrip ? worstGapTrip.lastValidFixAt : latestEnd,
    gapCount,
    maxGapMinutes,
    invalidPoints,
    duplicatePoints,
    affectedTripIds: affected.map((trip) => trip.id),
    explanation: explanationByIssue[issueType],
  };
}

function recurringRoutesFor(s: Snapshot, scope: Scope): RecurringRoute[] {
  const groups = new Map<
    string,
    { originName: string; destinationName: string; axles: AxleCount; trips: TripRecord[]; vehicleIds: Set<string> }
  >();

  for (const trip of scopedTrips(s, scope)) {
    if (trip.status !== 'completed') continue;
    const axles = s.vehicleById.get(trip.vehicleId)?.axles;
    if (!axles) continue;
    const routeKey = `${trip.originName}|${trip.destinationName}|${axles}`;
    const group = groups.get(routeKey) ?? {
      originName: trip.originName,
      destinationName: trip.destinationName,
      axles,
      trips: [],
      vehicleIds: new Set<string>(),
    };
    group.trips.push(trip);
    group.vehicleIds.add(trip.vehicleId);
    groups.set(routeKey, group);
  }

  const routes: RecurringRoute[] = Array.from(groups, ([routeKey, group]) => {
    const byCost = sortByNumber(group.trips, (trip) => trip.tollCost, 'asc');
    const costs = byCost.map((trip) => trip.tollCost);
    const minCost = costs[0];
    const maxCost = costs[costs.length - 1];
    const tripCount = group.trips.length;
    const sampleTripIds = Array.from(
      new Set([byCost[0].id, byCost[byCost.length - 1].id, ...byCost.slice(1, 5).map((trip) => trip.id)]),
    ).slice(0, 6);
    return {
      routeKey,
      originName: group.originName,
      destinationName: group.destinationName,
      axles: group.axles,
      tripCount,
      vehicleIds: Array.from(group.vehicleIds),
      averageCost: roundMoney(fromCents(costs.reduce((sum, cost) => sum + cents(cost), 0)) / tripCount),
      minCost,
      maxCost,
      potentialDifference: roundMoney(maxCost - minCost),
      confidence:
        tripCount >= ROUTE_CONFIDENCE_STRONG ? 'strong' : tripCount >= ROUTE_CONFIDENCE_LIMITED ? 'limited' : 'insufficient',
      sampleTripIds,
    };
  });

  return sortByNumber(routes, (route) => route.potentialDifference);
}

function validateVehicleInput(input: VehicleInput): VehicleInput {
  const name = input.name.trim();
  if (name.length < 2 || name.length > 60) throw new Error('Vehicle name must be 2–60 characters.');
  if (!VEHICLE_TYPES.includes(input.vehicleType)) throw new Error('Choose a valid vehicle type.');
  if (!AXLE_OPTIONS.includes(input.axles)) throw new Error('Axle count must be 2, 3, 4 or 5.');
  const licensePlate = input.licensePlate?.trim() || null;
  if (licensePlate && licensePlate.length > 12) throw new Error('License plate must be 12 characters or fewer.');
  const vin = input.vin?.trim() || null;
  if (vin && vin.length !== 17) throw new Error('VIN must be exactly 17 characters.');
  return {
    name,
    vehicleType: input.vehicleType,
    axles: input.axles,
    sizeClass: SIZE_CLASS[input.axles],
    lengthFt: LENGTH_FT[input.axles],
    licensePlate,
    vin,
    transponderId: input.transponderId?.trim() || null,
    active: input.active,
  };
}

function ensurePlateAvailable(s: Snapshot, licensePlate: string | null, ownId?: string): void {
  if (!licensePlate) return;
  const taken = s.vehicles.some((vehicle) => vehicle.id !== ownId && vehicle.licensePlate === licensePlate);
  if (taken) throw new Error('Another vehicle already uses this license plate.');
}

function nextImportId(): string {
  return `IMP-${pad(base().imports.length + demo().importJobs.length + 1, 4)}`;
}

function makeJob(fields: Omit<ImportJob, 'id' | 'finishedAt'> & { startedAt: string }): ImportJob {
  return { ...fields, id: nextImportId(), finishedAt: new Date().toISOString() };
}

async function runPipeline(onProgress?: ProgressCallback): Promise<void> {
  for (let index = 0; index < PIPELINE_STEPS.length; index++) {
    onProgress?.({
      stepIndex: index,
      step: PIPELINE_STEPS[index],
      percent: Math.round(((index + 1) / PIPELINE_STEPS.length) * 100),
    });
    await wait(PIPELINE_STEP_MS);
  }
}

interface ParsedVehicles {
  valid: VehicleInput[];
  issues: ImportIssue[];
  totalRecords: number;
  invalidRecords: number;
  duplicateRecords: number;
}

function parseVehicleCsv(text: string, takenPlates: Set<string>): ParsedVehicles {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const header = (lines[0] ?? '').split(',').map((column) => column.trim().toLowerCase());
  const missing = ['name', 'vehicle_type', 'axles'].filter((column) => !header.includes(column));

  if (lines.length === 0 || missing.length > 0) {
    return {
      valid: [],
      totalRecords: 0,
      invalidRecords: 0,
      duplicateRecords: 0,
      issues: [
        {
          id: 'ISS-HEADER',
          severity: 'error',
          line: 1,
          message: lines.length === 0 ? 'The file is empty.' : `Missing required column(s): ${missing.join(', ')}.`,
        },
      ],
    };
  }

  const valid: VehicleInput[] = [];
  const issues: ImportIssue[] = [];
  let invalidRecords = 0;
  let duplicateRecords = 0;

  for (let lineIndex = 1; lineIndex < lines.length; lineIndex++) {
    const cells = lines[lineIndex].split(',').map((cell) => cell.trim());
    const read = (column: string) => {
      const position = header.indexOf(column);
      return position >= 0 ? (cells[position] ?? '') : '';
    };
    const line = lineIndex + 1;
    const name = read('name');
    const vehicleType = read('vehicle_type');
    const axles = Number(read('axles'));
    const licensePlate = read('license_plate') || null;

    const rejection = !name || name.length > 60
      ? 'Name is required (max 60 characters).'
      : !VEHICLE_TYPES.includes(vehicleType as VehicleType)
        ? `Unknown vehicle type "${vehicleType}".`
        : !AXLE_OPTIONS.includes(axles as AxleCount)
          ? `Axle count must be between 2 and 5 (got ${read('axles')}).`
          : null;

    if (rejection) {
      invalidRecords += 1;
      issues.push({ id: `ISS-L${line}`, severity: 'error', line, message: `${rejection} Row rejected.` });
      continue;
    }
    if (licensePlate && takenPlates.has(licensePlate)) {
      duplicateRecords += 1;
      issues.push({ id: `ISS-L${line}`, severity: 'warning', line, message: 'License plate already exists on another vehicle. Row skipped.' });
      continue;
    }
    if (licensePlate) takenPlates.add(licensePlate);

    valid.push({
      name,
      vehicleType: vehicleType as VehicleType,
      axles: axles as AxleCount,
      sizeClass: SIZE_CLASS[axles as AxleCount],
      lengthFt: LENGTH_FT[axles as AxleCount],
      licensePlate,
      vin: read('vin') || null,
      transponderId: read('transponder_id') || null,
      active: true,
    });
  }

  return { valid, issues, totalRecords: lines.length - 1, invalidRecords, duplicateRecords };
}

function warningsFor(trip: TripRecord, uncertainTolls: number): string[] {
  const warnings: string[] = [];
  if (trip.status === 'flagged' && trip.flagReason) warnings.push(`Flagged: ${trip.flagReason}.`);
  if (trip.status === 'processing_failed') {
    warnings.push('Toll calculation failed for this trip. Totals show $0.00 until it is reprocessed.');
  }
  if (trip.gapCount > 0) warnings.push(`${trip.gapCount} GPS gap(s) detected, longest ${trip.maxGapMinutes} min.`);
  if (trip.invalidPoints > 0) warnings.push(`${trip.invalidPoints} invalid coordinate point(s) removed from the trace.`);
  if (trip.duplicatePoints > 0) warnings.push(`${trip.duplicatePoints} duplicate GPS point(s) ignored.`);
  if (uncertainTolls > 0) warnings.push(`${uncertainTolls} toll(s) need review because the plaza match is uncertain.`);
  return warnings;
}

function processingJob(kind: 'trips' | 'tolls', startedAt: string, s: Snapshot): ImportJob {
  const failed = s.trips.filter((trip) => trip.status === 'processing_failed').length;
  const issues: ImportIssue[] =
    failed > 0
      ? [{ id: `ISS-${kind}-${failed}`, severity: 'warning', line: null, message: `${failed} trip(s) failed toll calculation and need reprocessing.` }]
      : [];
  return makeJob({
    kind,
    fileName: kind === 'trips' ? 'Trip reprocessing run' : 'Toll reprocessing run',
    fileSizeBytes: 0,
    state: issues.length ? 'completed_with_warnings' : 'completed',
    startedAt,
    isDemo: true,
    counts: {
      totalRecords: kind === 'trips' ? s.trips.length : s.tolls.length,
      validRecords: kind === 'trips' ? s.trips.length - failed : s.tolls.length,
      duplicateRecords: 0,
      invalidRecords: 0,
      vehiclesProcessed: s.vehicles.filter((vehicle) => vehicle.active).length,
      tripsCreated: kind === 'trips' ? s.trips.length : 0,
      tollsGenerated: kind === 'tolls' ? s.tolls.length : 0,
      failedJobs: failed,
    },
    issues,
  });
}

function toCsvTollRows(tolls: MockToll[]) {
  return tolls.map((toll) => [
    toll.id,
    toll.vehicleId,
    toll.tripId,
    toll.facilityName,
    toll.road,
    toll.tollType,
    toll.detection,
    toll.entryName,
    toll.exitName,
    toll.timestamp,
    toll.calculatedToll.toFixed(2),
    toll.status,
    toll.currency,
  ]);
}

function dailyVehicleRows(s: Snapshot, filters: ReportFilters): DailyVehicleSummary[] {
  const groups = new Map<string, { vehicleId: string; date: string; trips: number; tollCount: number; cents: number }>();
  for (const trip of scopedTrips(s, filters)) {
    const date = toDateKey(trip.startTime);
    const key = `${trip.vehicleId}|${date}`;
    const group = groups.get(key) ?? { vehicleId: trip.vehicleId, date, trips: 0, tollCount: 0, cents: 0 };
    group.trips += 1;
    group.tollCount += trip.tollCount;
    group.cents += cents(trip.tollCost);
    groups.set(key, group);
  }
  return Array.from(groups.values())
    .sort((a, b) => (a.vehicleId === b.vehicleId ? a.date.localeCompare(b.date) : a.vehicleId.localeCompare(b.vehicleId)))
    .map((group) => ({
      vehicleId: group.vehicleId,
      date: group.date,
      trips: group.trips,
      tollCount: group.tollCount,
      totalCost: fromCents(group.cents),
      currency: 'USD' as const,
    }));
}

export const mockApi: TollTallyAPI = {
  // Dashboard and analytics

  async getSummary(filters) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const trips = scopedTrips(s, filters);
    const tolls = scopedTolls(s, filters);
    const vehicleIds = new Set(trips.map((trip) => trip.vehicleId));
    const vehicles = filters.from || filters.to ? s.vehicles.filter((vehicle) => vehicleIds.has(vehicle.id)) : s.vehicles;
    return {
      totalVehicles: vehicles.length,
      totalTrips: trips.length,
      totalDistanceKm: roundKm(trips.reduce((sum, trip) => sum + trip.distanceKm, 0)),
      tollTrips: trips.filter((trip) => (trip.tollCount ?? 0) > 0).length,
      totalTolls: tolls.length,
      totalTollExpense: sumMoney(trips.map((trip) => trip.tollCost)),
      highCostTolls: tolls.filter((toll) => toll.calculatedToll >= HIGH_COST_TOLL_USD).length,
      flaggedTrips: trips.filter((trip) => trip.status === 'flagged').length,
      currency: 'USD',
    } satisfies FleetSummary;
  },
  async getLatestReportingDate() {
    return scopedTrips(snapshot(), {}).reduce<string | null>((latest, trip) => {
      const day = toDateKey(trip.startTime);
      return latest === null || day > latest ? day : latest;
    }, null);
  },

  async getTollTrends(filters) {
    await wait(READ_LATENCY_MS);
    return buildTrend(snapshot(), filters, filters.granularity ?? 'day');
  },

  async getTollFrequency(filters) {
    await wait(READ_LATENCY_MS);
    return buildTrend(snapshot(), filters, 'day').map(
      (point): FrequencyPoint => ({ date: point.bucket, tollCount: point.tollCount }),
    );
  },

  async getExpenseDistribution(filters) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const tolls = scopedTolls(s, filters);
    return AXLE_OPTIONS.map((axles): ExpenseSlice => {
      const rows = tolls.filter((toll) => s.vehicleById.get(toll.vehicleId)?.axles === axles);
      return {
        axles,
        label: `${axles}-axle`,
        tollCount: rows.length,
        tollExpense: sumMoney(rows.map((toll) => toll.calculatedToll)),
      };
    });
  },

  async getVehicleRanking(filters) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const tolls = scopedTolls(s, filters);
    const rankings = s.vehicles
      .map((vehicle): VehicleRanking => ({
        vehicleId: vehicle.id,
        name: vehicle.name,
        tollExpense: sumMoney(tolls.filter((toll) => toll.vehicleId === vehicle.id).map((toll) => toll.calculatedToll)),
        trips: scopedTrips(s, { ...filters, vehicleId: vehicle.id }).length,
      }))
      .filter((ranking) => ranking.trips > 0);
    return sortByNumber(rankings, (ranking) => ranking.tollExpense).slice(0, filters.limit ?? 8);
  },

  async getFacilityActivity(filters) {
    await wait(READ_LATENCY_MS);
    const groups = new Map<string, { facility: MockToll; count: number; cents: number }>();
    for (const toll of scopedTolls(snapshot(), filters)) {
      const group = groups.get(toll.facilityId) ?? { facility: toll, count: 0, cents: 0 };
      group.count += 1;
      group.cents += cents(toll.calculatedToll);
      groups.set(toll.facilityId, group);
    }
    const rows = Array.from(groups.entries()).map(
      ([facilityId, group]): FacilityActivity => ({
        facilityId,
        name: group.facility.facilityName,
        road: group.facility.road,
        lat: group.facility.lat,
        lng: group.facility.lng,
        tollCount: group.count,
        tollExpense: fromCents(group.cents),
      }),
    );
    return sortByNumber(rows, (row) => row.tollExpense);
  },

  async getHourlyCosts(filters) {
    await wait(READ_LATENCY_MS);
    const hours = Array.from({ length: 24 }, () => ({ tollCount: 0, cents: 0 }));
    for (const toll of scopedTolls(snapshot(), filters)) {
      const hour = hours[utcHourOf(toll.timestamp)];
      hour.tollCount += 1;
      hour.cents += cents(toll.calculatedToll);
    }
    return hours.map(
      (hour, index): HourlyCost => ({ hour: index, tollCount: hour.tollCount, totalCost: fromCents(hour.cents) }),
    );
  },

  // Vehicles

  async getVehicles(filters: VehicleFilters = {}) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    return s.vehicles
      .filter((vehicle) => {
        if (filters.vehicleType && filters.vehicleType !== 'all' && vehicle.vehicleType !== filters.vehicleType) return false;
        if (filters.status && filters.status !== 'all' && (filters.status === 'active') !== vehicle.active) return false;
        return matchesSearch(filters.search, [vehicle.id, vehicle.name, vehicle.licensePlate ?? '']);
      })
      .map((vehicle) => summarizeVehicle(s, vehicle, filters));
  },

  async getVehicle(id, filters = {}) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const vehicle = s.vehicleById.get(id);
    if (!vehicle) throw new Error('Vehicle not found.');
    const scope = { ...filters, vehicleId: id };
    const details: VehicleDetails = {
      ...summarizeVehicle(s, vehicle, filters),
      recentTrips: sortByNumber(scopedTrips(s, scope), (trip) => Date.parse(trip.startTime))
        .slice(0, 8)
        .map(stripRoute),
      topRoads: roadExpenses(scopedTolls(s, scope)),
      trend: buildTrend(s, scope, 'week'),
      gpsHealth: gpsHealthFor(s, vehicle, filters),
    };
    return details;
  },

  async createVehicle(data) {
    await wait(WRITE_LATENCY_MS);
    const s = snapshot();
    const input = validateVehicleInput(data);
    ensurePlateAvailable(s, input.licensePlate);
    const vehicle: Vehicle = {
      ...input,
      id: nextVehicleId(s),
      origin: 'manual',
      createdAt: new Date().toISOString(),
    };
    demo().createdVehicles.push(vehicle);
    persistDemo();
    return vehicle;
  },

  async updateVehicle(id, data) {
    await wait(WRITE_LATENCY_MS);
    const s = snapshot();
    const existing = s.vehicleById.get(id);
    if (!existing) throw new Error('Vehicle not found.');
    const input = validateVehicleInput(data);
    ensurePlateAvailable(s, input.licensePlate, id);
    demo().vehicleEdits[id] = input;
    persistDemo();
    return { ...existing, ...input };
  },

  async setVehicleStatus(id, active) {
    await wait(WRITE_LATENCY_MS);
    const s = snapshot();
    const existing = s.vehicleById.get(id);
    if (!existing) throw new Error('Vehicle not found.');
    demo().vehicleEdits[id] = { ...demo().vehicleEdits[id], active };
    persistDemo();
    return { ...existing, active };
  },

  async deleteVehicle(id) {
    await wait(WRITE_LATENCY_MS);
    const s = snapshot();
    const vehicle = s.vehicleById.get(id);
    if (!vehicle) throw new Error('Vehicle not found.');
    if (vehicle.origin === 'seed') {
      throw new Error('Imported fleet vehicles cannot be deleted. Deactivate the vehicle instead.');
    }
    if (s.trips.some((trip) => trip.vehicleId === id)) {
      throw new Error('This vehicle has trip history and cannot be deleted. Deactivate it instead.');
    }
    const state = demo();
    state.createdVehicles = state.createdVehicles.filter((item) => item.id !== id);
    delete state.vehicleEdits[id];
    persistDemo();
  },

  // Trips

  async getTrips(filters = {}) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const sorted = sortByNumber(
      filterTrips(s, filters),
      (trip) => TRIP_SORT[filters.sortBy ?? 'startTime'](trip),
      filters.sortDir ?? 'desc',
    );
    const page = paginate(sorted, filters.page, filters.pageSize);
    return { ...page, items: page.items.map(stripRoute) };
  },

  async getTripSummary(filters = {}) {
    await wait(READ_LATENCY_MS);
    const trips = filterTrips(snapshot(), filters);
    return {
      totalTrips: trips.length,
      totalDistanceKm: roundKm(trips.reduce((sum, trip) => sum + trip.distanceKm, 0)),
      totalTollCost: sumMoney(trips.map((trip) => trip.tollCost)),
      flaggedTrips: trips.filter((trip) => trip.status === 'flagged').length,
    } satisfies TripSummary;
  },

  async getTrip(id): Promise<TripDetails> {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const record = s.tripById.get(id);
    if (!record) throw new Error('Trip not found.');
    const tolls = sortByNumber(
      s.tolls.filter((toll) => toll.tripId === id),
      (toll) => Date.parse(toll.timestamp),
      'asc',
    );
    const uncertainTolls = tolls.filter((toll) => toll.status === 'uncertain').length;
    return {
      ...stripRoute(record),
      route: record.route,
      gaps: record.gaps,
      tolls,
      warnings: warningsFor(record, uncertainTolls),
    };
  },

  async setTripBookmark(id, bookmarked) {
    await wait(WRITE_LATENCY_MS);
    if (!snapshot().tripById.has(id)) throw new Error('Trip not found.');
    const state = demo();
    const ids = new Set(state.bookmarkedTripIds);
    if (bookmarked) ids.add(id);
    else ids.delete(id);
    state.bookmarkedTripIds = [...ids];
    persistDemo();
    return { bookmarked };
  },

  async getFlaggedTrips(filters = {}) {
    await wait(READ_LATENCY_MS);
    const flagged = scopedTrips(snapshot(), filters).filter((trip) => trip.status === 'flagged');
    return sortByNumber(flagged, (trip) => Date.parse(trip.startTime)).map(stripRoute);
  },

  async resolveFlaggedTrip(id) {
    await wait(WRITE_LATENCY_MS);
    const trip = snapshot().tripById.get(id);
    if (!trip) throw new Error('Trip not found.');
    if (trip.status !== 'flagged') throw new Error('Only flagged trips can be resolved.');
    const state = demo();
    if (!state.resolvedTripIds.includes(id)) state.resolvedTripIds.push(id);
    persistDemo();
    const resolved = snapshot().tripById.get(id);
    if (!resolved) throw new Error('Trip not found.');
    return stripRoute(resolved);
  },

  // Toll transactions

  async getTolls(filters = {}) {
    await wait(READ_LATENCY_MS);
    const sortValue =
      filters.sortBy === 'calculatedToll'
        ? (toll: MockToll) => toll.calculatedToll
        : (toll: MockToll) => Date.parse(toll.timestamp);
    const sorted = sortByNumber(filterTolls(snapshot(), filters), sortValue, filters.sortDir ?? 'desc');
    return paginate(sorted, filters.page, filters.pageSize);
  },

  async getTollSummary(filters = {}) {
    await wait(READ_LATENCY_MS);
    const tolls = scopedTolls(snapshot(), filters);
    const totalTollExpense = sumMoney(tolls.map((toll) => toll.calculatedToll));
    return {
      totalTolls: tolls.length,
      totalTollExpense,
      averageToll: tolls.length ? roundMoney(totalTollExpense / tolls.length) : 0,
      highestToll: tolls.reduce((max, toll) => Math.max(max, toll.calculatedToll), 0),
      uncertainTolls: tolls.filter((toll) => toll.status === 'uncertain').length,
      gpsTolls: tolls.filter((toll) => toll.detection === 'GPS').length,
      barrierTolls: tolls.filter((toll) => toll.tollType === 'barrier').length,
      ticketTolls: tolls.filter((toll) => toll.tollType === 'ticket').length,
    } satisfies TollSummary;
  },

  async getToll(id) {
    await wait(READ_LATENCY_MS);
    const toll = snapshot().tolls.find((item) => item.id === id);
    if (!toll) throw new Error('Toll transaction not found.');
    return toll;
  },

  // Imports and processing

  async getImportStatus() {
    await wait(READ_LATENCY_MS);
    return [...base().imports, ...demo().importJobs].sort(
      (a, b) => Date.parse(b.startedAt) - Date.parse(a.startedAt),
    );
  },

  async importVehicles(file): Promise<ImportResult> {
    const startedAt = new Date().toISOString();
    if (!file.name.toLowerCase().endsWith('.csv')) throw new Error('Vehicle imports must be a .csv file.');
    const parsed = parseVehicleCsv(
      await file.text(),
      new Set(snapshot().vehicles.map((vehicle) => vehicle.licensePlate).filter((plate): plate is string => !!plate)),
    );
    await runPipeline();

    for (const input of parsed.valid) {
      const vehicle: Vehicle = {
        ...input,
        id: nextVehicleId(snapshot()),
        origin: 'csv',
        createdAt: new Date().toISOString(),
      };
      demo().createdVehicles.push(vehicle);
    }

    const job = makeJob({
      kind: 'vehicles',
      fileName: file.name,
      fileSizeBytes: file.size,
      state: parsed.valid.length === 0 ? 'failed' : parsed.issues.length ? 'completed_with_warnings' : 'completed',
      startedAt,
      isDemo: false,
      counts: {
        totalRecords: parsed.totalRecords,
        validRecords: parsed.valid.length,
        duplicateRecords: parsed.duplicateRecords,
        invalidRecords: parsed.invalidRecords,
        vehiclesProcessed: parsed.valid.length,
        tripsCreated: 0,
        tollsGenerated: 0,
        failedJobs: 0,
      },
      issues: parsed.issues,
    });
    demo().importJobs.push(job);
    persistDemo();
    return { job };
  },

  async importGps(file): Promise<ImportResult> {
    const startedAt = new Date().toISOString();
    if (!file.name.toLowerCase().endsWith('.parquet')) throw new Error('GPS imports must be a .parquet file.');
    if (file.size === 0) throw new Error('The selected file is empty.');

    // Simulated parse: counts are derived from the file size and labelled as demo output.
    const totalRecords = Math.max(1000, Math.round(file.size / 96));
    const invalidRecords = Math.round(totalRecords * 0.011);
    const duplicateRecords = Math.round(totalRecords * 0.024);
    const validRecords = totalRecords - invalidRecords - duplicateRecords;
    const tripsCreated = Math.round(validRecords / 310);
    const issues: ImportIssue[] =
      invalidRecords > 0
        ? [
            {
              id: `ISS-${pad(totalRecords % 9973, 4)}`,
              severity: 'warning',
              line: null,
              message: `${invalidRecords} GPS points had out-of-range coordinates and were excluded.`,
            },
          ]
        : [];

    await runPipeline();
    const job = makeJob({
      kind: 'gps',
      fileName: file.name,
      fileSizeBytes: file.size,
      state: issues.length ? 'completed_with_warnings' : 'completed',
      startedAt,
      isDemo: true,
      counts: {
        totalRecords,
        validRecords,
        duplicateRecords,
        invalidRecords,
        vehiclesProcessed: Math.min(base().vehicles.length, Math.max(8, Math.round(file.size / 900_000))),
        tripsCreated,
        tollsGenerated: Math.round(tripsCreated * 2.4),
        failedJobs: 0,
      },
      issues,
    });
    demo().importJobs.push(job);
    persistDemo();
    return { job };
  },

  async processTrips(onProgress): Promise<ImportResult> {
    const startedAt = new Date().toISOString();
    const s = snapshot();
    await runPipeline(onProgress);
    const job = processingJob('trips', startedAt, s);
    demo().importJobs.push(job);
    persistDemo();
    return { job };
  },

  async processTolls(onProgress): Promise<ImportResult> {
    const startedAt = new Date().toISOString();
    const s = snapshot();
    await runPipeline(onProgress);
    const job = processingJob('tolls', startedAt, s);
    demo().importJobs.push(job);
    persistDemo();
    return { job };
  },

  // Toll intelligence

  async getExpensiveRoads(filters) {
    await wait(READ_LATENCY_MS);
    return roadExpenses(scopedTolls(snapshot(), filters));
  },

  async getGpsHealth(filters = {}) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    return s.vehicles.map((vehicle) => gpsHealthFor(s, vehicle, filters));
  },

  async getCostPerKm(filters = {}) {
    await wait(READ_LATENCY_MS);
    const s = snapshot();
    const efficiency = s.vehicles
      .map((vehicle) => summarizeVehicle(s, vehicle, filters))
      .filter((summary) => summary.totalTrips > 0 && summary.costPerKm !== null)
      .map(
        (summary): VehicleEfficiency => ({
          vehicleId: summary.id,
          name: summary.name,
          distanceKm: summary.totalDistanceKm,
          tollExpense: summary.tollExpense,
          costPerKm: summary.costPerKm ?? 0,
          trips: summary.totalTrips,
        }),
      );
    return sortByNumber(efficiency, (row) => row.costPerKm ?? 0);
  },

  async getRecurringRoutes(filters = {}) {
    await wait(READ_LATENCY_MS);
    return recurringRoutesFor(snapshot(), filters);
  },

  async getSavingsOpportunities(filters = {}) {
    await wait(READ_LATENCY_MS);
    return recurringRoutesFor(snapshot(), filters)
      .filter((route) => route.potentialDifference > 0)
      .map(
        (route): SavingsOpportunity => ({
          ...route,
          insight: `Similar ${route.axles}-axle journeys from ${route.originName} to ${route.destinationName} cost between ${formatCurrency(route.minCost)} and ${formatCurrency(route.maxCost)} in tolls. Review the higher-cost trips for possible route optimization.`,
        }),
      );
  },

  // Reports and exports

  async getDailyVehicleSummary(filters) {
    await wait(READ_LATENCY_MS);
    return dailyVehicleRows(snapshot(), filters);
  },

  async exportTrips(filters = {}) {
    await wait(READ_LATENCY_MS);
    const rows = filterTrips(snapshot(), filters).map((trip) => [
      trip.id,
      trip.vehicleId,
      trip.startTime,
      trip.endTime,
      trip.distanceKm,
      trip.tollCount,
      trip.tollCost.toFixed(2),
      trip.currency,
    ]);
    return csvBlob(
      ['trip_id', 'vehicle_id', 'start_time', 'end_time', 'distance_km', 'toll_count', 'toll_cost', 'currency'],
      rows,
    );
  },

  async exportTolls(filters = {}) {
    await wait(READ_LATENCY_MS);
    return csvBlob(
      [
        'toll_id',
        'vehicle_id',
        'trip_id',
        'facility',
        'road',
        'toll_type',
        'detection',
        'entry',
        'exit',
        'timestamp',
        'cost',
        'status',
        'currency',
      ],
      toCsvTollRows(filterTolls(snapshot(), filters)),
    );
  },

  async exportDailySummary(filters = {}) {
    await wait(READ_LATENCY_MS);
    const rows = dailyVehicleRows(snapshot(), filters).map((row) => [
      row.vehicleId,
      row.date,
      row.trips,
      row.tollCount,
      row.totalCost.toFixed(2),
      row.currency,
    ]);
    return csvBlob(['vehicle_id', 'date', 'trips', 'toll_count', 'total_cost', 'currency'], rows);
  },

  // Demo controls

  async resetDemoData() {
    await wait(WRITE_LATENCY_MS);
    clearDemoState();
    demoState = emptyDemoState();
  },
};

export type { VehicleType, TrendGranularity };
