import {
  AXLE_MULTIPLIER,
  CURRENCY,
  DATA_START,
  LENGTH_FT,
  SIZE_CLASS,
} from '@/lib/constants';
import { countDaysInclusive, shiftDateKey, utcHourOf } from '@/lib/dates';
import { haversineKm } from '@/lib/geo';
import { roundKm, roundMoney, sumMoney } from '@/lib/money';
import type {
  AxleCount,
  DetectionSource,
  GpsGap,
  GpsIssueType,
  GpsQuality,
  ImportJob,
  ImportState,
  TollRates,
  TollTransaction,
  TollType,
  Trip,
  TripStatus,
  Vehicle,
  VehicleType,
} from '@/types';

export interface TollFacility {
  id: string;
  name: string;
  road: string;
  tollType: TollType;
  lat: number;
  lng: number;
  baseToll: number;
  hasTagRate: boolean;
  hasPlateRate: boolean;
  hasExpressRate: boolean;
}

export type MockToll = TollTransaction & { calculatedToll: number; currency: string; timestamp: string; lat: number; lng: number };

export interface TripRecord extends Trip {
  tollCost: number;
  tollCount: number;
  currency: string;
  route: RoutePoint[];
  gaps: GpsGap[];
}

export interface RoutePoint {
  lat: number;
  lng: number;
  timestamp: string;
  afterGap: boolean;
}

export interface MockDataset {
  vehicles: Vehicle[];
  trips: TripRecord[];
  tolls: MockToll[];
  imports: ImportJob[];
}

interface Place {
  name: string;
  lat: number;
  lng: number;
}

interface RouteVariant {
  facilityIds: string[];
  detour?: { lat: number; lng: number };
  weight: number;
}

interface Corridor {
  origin: Place;
  destination: Place;
  weight: number;
  variants: RouteVariant[];
}

type FlagKind = 'gap' | 'match' | 'duplicate' | 'invalid';

interface Stop extends Place {
  facility?: TollFacility;
}

interface TripDraft {
  vehicle: Vehicle;
  corridor: Corridor;
  variant: RouteVariant;
  startMs: number;
  speedKmh: number;
  status: TripStatus;
  flagKind: FlagKind | null;
  flagReason: string | null;
  gpsQuality: GpsQuality;
  gapCount: number;
  invalidPoints: number;
  duplicatePoints: number;
}

const TRIP_COUNT = 320;
const SEED = 20261209;
const VEHICLE_CREATED_AT = '2026-09-01T00:00:00.000Z';
const DAY_COUNT = countDaysInclusive(DATA_START, '2026-12-09');
const FLEET_PREFIXES = ['Atlas', 'Beacon', 'Cedar', 'Delta', 'Ember', 'Falcon', 'Granite', 'Harbor', 'Iron', 'Juniper'];
const PLATE_STATES = ['NJ', 'PA', 'OH', 'TX', 'FL', 'IL', 'MD', 'MA'];
const VEHICLE_COUNT = 40;
const INACTIVE_FROM_INDEX = 36;

const FLAG_REASONS: ReadonlyArray<{ text: string; kind: FlagKind }> = [
  { text: 'GPS gap near a toll plaza', kind: 'gap' },
  { text: 'Toll plaza not matched to GPS trace', kind: 'match' },
  { text: 'Duplicate GPS burst', kind: 'duplicate' },
  { text: 'Invalid coordinates in trace', kind: 'invalid' },
];

export const TOLL_FACILITIES: TollFacility[] = [
  { id: 'F01', name: 'Delaware Memorial Bridge', road: 'I-95', tollType: 'barrier', lat: 39.5566, lng: -75.529, baseToll: 12, hasTagRate: true, hasPlateRate: true, hasExpressRate: false },
  { id: 'F02', name: 'PA Turnpike – Harrisburg East', road: 'PA Turnpike (I-76)', tollType: 'ticket', lat: 40.2581, lng: -76.727, baseToll: 18, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F03', name: 'PA Turnpike – Breezewood', road: 'PA Turnpike (I-70/I-76)', tollType: 'ticket', lat: 39.9908, lng: -78.11, baseToll: 22, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F04', name: 'NJ Turnpike – Interchange 6', road: 'NJ Turnpike (I-95)', tollType: 'barrier', lat: 40.2, lng: -74.77, baseToll: 15, hasTagRate: true, hasPlateRate: true, hasExpressRate: true },
  { id: 'F05', name: 'NJ Turnpike – Newark Bay', road: 'NJ Turnpike (I-95)', tollType: 'barrier', lat: 40.687, lng: -74.15, baseToll: 11, hasTagRate: true, hasPlateRate: false, hasExpressRate: true },
  { id: 'F07', name: 'Ohio Turnpike – Elyria', road: 'Ohio Turnpike (I-80)', tollType: 'ticket', lat: 41.37, lng: -82.11, baseToll: 14, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F08', name: 'Indiana Toll Road – Lake Station', road: 'Indiana Toll Road (I-80/90)', tollType: 'barrier', lat: 41.55, lng: -87.21, baseToll: 17, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F09', name: 'Chicago Skyway', road: 'Chicago Skyway (I-90)', tollType: 'barrier', lat: 41.7, lng: -87.64, baseToll: 5, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F10', name: 'Florida Turnpike – Fort Pierce', road: 'Florida Turnpike (SR 91)', tollType: 'ticket', lat: 27.45, lng: -80.36, baseToll: 10, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F11', name: 'Kansas Turnpike – Wichita', road: 'Kansas Turnpike (I-35)', tollType: 'ticket', lat: 37.63, lng: -97.35, baseToll: 9, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F12', name: 'Turner Turnpike – Stroud', road: 'Turner Turnpike (I-44)', tollType: 'ticket', lat: 35.76, lng: -96.65, baseToll: 6, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
  { id: 'F13', name: 'SH 130 – Georgetown', road: 'SH 130', tollType: 'open_road', lat: 30.64, lng: -97.69, baseToll: 9, hasTagRate: true, hasPlateRate: true, hasExpressRate: true },
  { id: 'F14', name: 'Dallas North Tollway – Frankford', road: 'Dallas North Tollway (SH 190)', tollType: 'open_road', lat: 33.037, lng: -96.82, baseToll: 3, hasTagRate: true, hasPlateRate: true, hasExpressRate: false },
  { id: 'F16', name: 'Garden State Parkway – Cheesequake', road: 'Garden State Parkway', tollType: 'barrier', lat: 40.44, lng: -74.28, baseToll: 8, hasTagRate: true, hasPlateRate: true, hasExpressRate: false },
  { id: 'F17', name: 'Chesapeake Bay Bridge – Kent Island', road: 'US 50 (Bay Bridge)', tollType: 'barrier', lat: 38.99, lng: -76.36, baseToll: 16, hasTagRate: true, hasPlateRate: true, hasExpressRate: false },
  { id: 'F18', name: 'Massachusetts Turnpike – Auburn', road: 'Mass Pike (I-90)', tollType: 'ticket', lat: 42.19, lng: -71.85, baseToll: 13, hasTagRate: true, hasPlateRate: false, hasExpressRate: false },
];

const FACILITY_BY_ID = new Map(TOLL_FACILITIES.map((facility) => [facility.id, facility]));

const NEWARK: Place = { name: 'Newark, NJ', lat: 40.7357, lng: -74.1724 };
const PITTSBURGH: Place = { name: 'Pittsburgh, PA', lat: 40.4406, lng: -79.9959 };
const BALTIMORE: Place = { name: 'Baltimore, MD', lat: 39.2904, lng: -76.6122 };
const CHICAGO: Place = { name: 'Chicago, IL', lat: 41.8781, lng: -87.6298 };
const CLEVELAND: Place = { name: 'Cleveland, OH', lat: 41.4993, lng: -81.6944 };
const DALLAS: Place = { name: 'Dallas, TX', lat: 32.7767, lng: -96.797 };
const WICHITA: Place = { name: 'Wichita, KS', lat: 37.6872, lng: -97.3301 };
const AUSTIN: Place = { name: 'Austin, TX', lat: 30.2672, lng: -97.7431 };
const MIAMI: Place = { name: 'Miami, FL', lat: 25.7617, lng: -80.1918 };
const JACKSONVILLE: Place = { name: 'Jacksonville, FL', lat: 30.3322, lng: -81.6557 };
const BOSTON: Place = { name: 'Boston, MA', lat: 42.3601, lng: -71.0589 };
const PHILADELPHIA: Place = { name: 'Philadelphia, PA', lat: 39.9526, lng: -75.1652 };
const ANNAPOLIS: Place = { name: 'Annapolis, MD', lat: 38.9784, lng: -76.4922 };
const NORFOLK: Place = { name: 'Norfolk, VA', lat: 36.8508, lng: -76.2859 };

const CORRIDORS: Corridor[] = [
  {
    origin: NEWARK,
    destination: PITTSBURGH,
    weight: 5,
    variants: [
      { facilityIds: ['F04', 'F02', 'F03'], weight: 2 },
      { facilityIds: ['F04', 'F02'], weight: 1 },
    ],
  },
  {
    origin: NEWARK,
    destination: BALTIMORE,
    weight: 4,
    variants: [
      { facilityIds: ['F05', 'F01'], weight: 2 },
      { facilityIds: ['F16', 'F01'], weight: 1 },
    ],
  },
  {
    origin: CHICAGO,
    destination: CLEVELAND,
    weight: 4,
    variants: [
      { facilityIds: ['F09', 'F08', 'F07'], weight: 2 },
      { facilityIds: ['F08', 'F07'], weight: 1 },
    ],
  },
  {
    origin: DALLAS,
    destination: WICHITA,
    weight: 3,
    variants: [
      { facilityIds: ['F12', 'F11'], weight: 2 },
      { facilityIds: ['F14', 'F12', 'F11'], weight: 1 },
    ],
  },
  {
    origin: AUSTIN,
    destination: DALLAS,
    weight: 3,
    variants: [
      { facilityIds: ['F13', 'F14'], weight: 2 },
      { facilityIds: ['F14'], weight: 1 },
    ],
  },
  {
    origin: MIAMI,
    destination: JACKSONVILLE,
    weight: 2,
    variants: [
      { facilityIds: ['F10'], weight: 2 },
      { facilityIds: [], detour: { lat: 27.9, lng: -81.2 }, weight: 1 },
    ],
  },
  {
    origin: BOSTON,
    destination: PHILADELPHIA,
    weight: 2,
    variants: [
      { facilityIds: ['F18', 'F04', 'F05'], weight: 2 },
      { facilityIds: ['F18'], weight: 1 },
    ],
  },
  {
    origin: ANNAPOLIS,
    destination: NORFOLK,
    weight: 2,
    variants: [
      { facilityIds: ['F17'], weight: 2 },
      { facilityIds: [], detour: { lat: 38.4, lng: -76.4 }, weight: 1 },
    ],
  },
];

function createRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type Random = () => number;

function pick<T>(items: readonly T[], random: Random): T {
  return items[Math.floor(random() * items.length)];
}

function pickWeighted<T>(items: readonly T[], weight: (item: T) => number, random: Random): T {
  const total = items.reduce((sum, item) => sum + weight(item), 0);
  let remaining = random() * total;
  for (const item of items) {
    remaining -= weight(item);
    if (remaining <= 0) return item;
  }
  return items[items.length - 1];
}

const pad = (value: number, length: number) => String(value).padStart(length, '0');
const round5 = (value: number) => Math.round(value * 100000) / 100000;
const isoFromMs = (ms: number) => new Date(Math.round(ms)).toISOString();

function dayStartMs(dayIndex: number): number {
  return Date.parse(`${shiftDateKey(DATA_START, dayIndex)}T00:00:00Z`);
}

function buildVehicles(): Vehicle[] {
  return Array.from({ length: VEHICLE_COUNT }, (_, index) => {
    const axles = axlesForIndex(index);
    const vehicleType: VehicleType =
      axles === 2 ? 'Box Truck' : axles === 3 ? 'Dump Truck' : axles === 4 ? 'Flatbed' : index % 20 === 18 ? 'Tanker' : 'Tractor-Trailer';
    return {
      id: `TRK-${101 + index}`,
      name: `${FLEET_PREFIXES[index % FLEET_PREFIXES.length]} ${pad(index + 1, 2)}`,
      vehicleType,
      axles,
      sizeClass: SIZE_CLASS[axles],
      lengthFt: LENGTH_FT[axles],
      licensePlate: index % 11 === 3 ? null : `${PLATE_STATES[index % PLATE_STATES.length]}-${4100 + index * 37}`,
      vin: index % 13 === 5 ? null : `1FVACWDT${pad(index + 1, 9)}`,
      transponderId: index % 9 === 4 ? null : `TP-${pad(700000 + index * 3791, 6)}`,
      active: index < INACTIVE_FROM_INDEX,
      origin: 'seed',
      createdAt: VEHICLE_CREATED_AT,
    };
  });
}

function axlesForIndex(index: number): AxleCount {
  const slot = index % 10;
  if (slot < 3) return 2;
  if (slot < 5) return 3;
  if (slot < 8) return 4;
  return 5;
}

function draftTrip(vehicles: Vehicle[], random: Random): TripDraft {
  const vehicle = pickWeighted(vehicles, (item) => (item.active ? 1 : 0.3), random);
  const corridor = pickWeighted(CORRIDORS, (item) => item.weight, random);
  const variant = pickWeighted(corridor.variants, (item) => item.weight, random);
  const dayIndex = Math.floor(random() * DAY_COUNT);
  const startHour = 5 + Math.floor(((random() + random()) / 2) * 15);
  const startMinute = Math.floor(random() * 60);
  const speedKmh = 56 + random() * 12;

  const processingFailed = random() < 0.03;
  const flagged = !processingFailed && random() < 0.08;
  const flag = flagged ? pick(FLAG_REASONS, random) : null;
  const status: TripStatus = processingFailed ? 'processing_failed' : flagged ? 'flagged' : 'completed';
  const gpsQuality: GpsQuality = flag
    ? flag.kind === 'gap' || flag.kind === 'invalid'
      ? 'poor'
      : 'fair'
    : random() < 0.18
      ? 'fair'
      : 'good';

  const gapCount =
    flag?.kind === 'gap' ? 1 + Math.floor(random() * 2) : gpsQuality === 'good' ? 0 : Math.floor(random() * 2);
  const invalidPoints =
    flag?.kind === 'invalid' ? 2 + Math.floor(random() * 4) : random() < 0.1 ? 1 + Math.floor(random() * 3) : 0;
  const duplicatePoints =
    flag?.kind === 'duplicate' ? 4 + Math.floor(random() * 6) : random() < 0.08 ? 1 + Math.floor(random() * 4) : 0;

  return {
    vehicle,
    corridor,
    variant,
    startMs: dayStartMs(dayIndex) + (startHour * 60 + startMinute) * 60_000,
    speedKmh,
    status,
    flagKind: flag?.kind ?? null,
    flagReason: flag?.text ?? null,
    gpsQuality,
    gapCount,
    invalidPoints,
    duplicatePoints,
  };
}

function buildStops(corridor: Corridor, variant: RouteVariant): Stop[] {
  const stops: Stop[] = [{ ...corridor.origin }];
  if (variant.detour) stops.push({ name: 'Detour', ...variant.detour });
  for (const facilityId of variant.facilityIds) {
    const facility = FACILITY_BY_ID.get(facilityId);
    if (facility) stops.push({ name: facility.name, lat: facility.lat, lng: facility.lng, facility });
  }
  stops.push({ ...corridor.destination });
  return stops;
}

function buildRoutePoints(
  stops: Stop[],
  stopKm: number[],
  timeAt: (km: number) => number,
  random: Random,
): RoutePoint[] {
  const points: Array<{ lat: number; lng: number; ms: number; afterGap: boolean }> = [];
  for (let i = 0; i < stops.length - 1; i++) {
    const from = stops[i];
    const to = stops[i + 1];
    const segmentKm = stopKm[i + 1] - stopKm[i];
    const steps = Math.max(2, Math.round(segmentKm / 5));
    const phase = random() * Math.PI * 2;
    for (let step = 0; step < steps; step++) {
      const t = step / steps;
      const wobble = 0.0022 * Math.sin(Math.PI * t) * Math.sin(phase + t * 6);
      points.push({
        lat: round5(from.lat + (to.lat - from.lat) * t + wobble),
        lng: round5(from.lng + (to.lng - from.lng) * t - wobble * 0.8),
        ms: timeAt(stopKm[i] + segmentKm * t),
        afterGap: false,
      });
    }
  }
  const last = stops[stops.length - 1];
  points.push({ lat: last.lat, lng: last.lng, ms: timeAt(stopKm[stopKm.length - 1]), afterGap: false });
  return points.map(({ lat, lng, ms, afterGap }) => ({ lat, lng, timestamp: isoFromMs(ms), afterGap }));
}

function applyGaps(route: RoutePoint[], gapCount: number, random: Random): GpsGap[] {
  if (gapCount === 0) return [];
  const positions = gapCount === 1 ? [0.45] : [0.3, 0.7];
  const specs = positions
    .map((position) => ({ index: Math.floor(route.length * position), drop: 4 + Math.floor(random() * 8) }))
    .filter((spec) => spec.index > 0 && spec.index + spec.drop < route.length - 1);

  const gaps: GpsGap[] = specs.map((spec) => {
    const from = route[spec.index - 1];
    const to = route[spec.index + spec.drop];
    return {
      startTime: from.timestamp,
      endTime: to.timestamp,
      minutes: Math.round((Date.parse(to.timestamp) - Date.parse(from.timestamp)) / 60_000),
      from: { lat: from.lat, lng: from.lng },
      to: { lat: to.lat, lng: to.lng },
    };
  });

  for (const spec of [...specs].reverse()) {
    route[spec.index + spec.drop].afterGap = true;
    route.splice(spec.index, spec.drop);
  }
  return gaps;
}

function buildRates(facility: TollFacility, amount: number): TollRates {
  const rates: TollRates = {};
  if (facility.hasTagRate) rates.tag = roundMoney(amount * 0.8);
  if (facility.tollType === 'barrier') rates.cash = roundMoney(amount * 1.25);
  if (facility.hasPlateRate) rates.plate = roundMoney(amount * 1.4);
  if (facility.hasExpressRate) rates.expressLane = roundMoney(amount * 0.85);
  return rates;
}

function buildTolls(
  draft: TripDraft,
  tripId: string,
  stops: Stop[],
  stopKm: number[],
  timeAt: (km: number) => number,
  random: Random,
  nextTollId: () => string,
): MockToll[] {
  const hour = utcHourOf(isoFromMs(draft.startMs));
  const peak = (hour >= 6 && hour <= 9) || (hour >= 15 && hour <= 18) ? 1.15 : 1;
  const tolls: MockToll[] = [];

  stops.forEach((stop, index) => {
    const facility = stop.facility;
    if (!facility) return;
    const amount = roundMoney(
      facility.baseToll * AXLE_MULTIPLIER[draft.vehicle.axles] * peak * (0.97 + random() * 0.06),
    );
    const detection: DetectionSource =
      facility.tollType === 'open_road' ? 'Transponder' : random() < 0.7 ? 'GPS' : 'Transponder';
    const uncertain = draft.status === 'flagged' && random() < 0.55;

    tolls.push({
      id: nextTollId(),
      tripId,
      vehicleId: draft.vehicle.id,
      facilityId: facility.id,
      facilityName: facility.name,
      road: facility.road,
      tollType: facility.tollType,
      detection,
      entryName: stops[index - 1].name,
      exitName: stops[index + 1].name,
      timestamp: isoFromMs(timeAt(stopKm[index])),
      calculatedToll: amount,
      currency: CURRENCY,
      status: uncertain ? 'uncertain' : 'calculated',
      rates: buildRates(facility, amount),
      lat: facility.lat,
      lng: facility.lng,
    });
  });

  return tolls;
}

function materializeTrip(
  draft: TripDraft,
  tripId: string,
  random: Random,
  nextTollId: () => string,
): { trip: TripRecord; tolls: MockToll[] } {
  const stops = buildStops(draft.corridor, draft.variant);
  const stopKm: number[] = [0];
  for (let i = 0; i < stops.length - 1; i++) {
    stopKm.push(stopKm[i] + haversineKm(stops[i], stops[i + 1]));
  }
  const straightKm = stopKm[stopKm.length - 1];
  const distanceKm = roundKm(straightKm * 1.12);
  const durationMinutes = Math.max(25, Math.round((distanceKm / draft.speedKmh) * 60));
  const startMs = draft.startMs;
  const endMs = startMs + durationMinutes * 60_000;
  const timeAt = (km: number) => startMs + (km / straightKm) * (endMs - startMs);

  const route = buildRoutePoints(stops, stopKm, timeAt, random);
  const gaps = applyGaps(route, draft.gapCount, random);
  const tolls =
    draft.status === 'processing_failed'
      ? []
      : buildTolls(draft, tripId, stops, stopKm, timeAt, random, nextTollId);
  const tollCharges = tolls.map((toll) => toll.calculatedToll);
  const tollCost = sumMoney(tollCharges);

  const trip: TripRecord = {
    id: tripId,
    vehicleId: draft.vehicle.id,
    originName: draft.corridor.origin.name,
    destinationName: draft.corridor.destination.name,
    startTime: isoFromMs(startMs),
    endTime: isoFromMs(endMs),
    durationMinutes,
    distanceKm,
    tollCount: tolls.length,
    tollCost,
    tollChargeRanges: tollCharges.length ? [{
      min: Math.min(...tollCharges), max: Math.max(...tollCharges), currency: CURRENCY,
    }] : [],
    currency: CURRENCY,
    status: draft.status,
    gpsQuality: draft.gpsQuality,
    invalidPoints: draft.invalidPoints,
    duplicatePoints: draft.duplicatePoints,
    gapCount: gaps.length,
    maxGapMinutes: gaps.reduce((max, gap) => Math.max(max, gap.minutes), 0),
    lastValidFixAt: gaps[0]?.startTime ?? isoFromMs(endMs),
    flagReason: draft.flagReason,
    route,
    gaps,
  };
  return { trip, tolls };
}

const GPS_WINDOWS: Array<[from: string, to: string]> = [
  ['2026-09-30', '2026-10-17'],
  ['2026-10-18', '2026-11-04'],
  ['2026-11-05', '2026-11-22'],
  ['2026-11-23', '2026-12-09'],
];

function buildImports(trips: TripRecord[], tolls: MockToll[]): ImportJob[] {
  const jobs: ImportJob[] = [];
  const nextJobId = () => `IMP-${pad(jobs.length + 1, 4)}`;
  const emptyCounts = {
    totalRecords: 0,
    validRecords: 0,
    duplicateRecords: 0,
    invalidRecords: 0,
    vehiclesProcessed: 0,
    tripsCreated: 0,
    tollsGenerated: 0,
    failedJobs: 0,
  };

  jobs.push({
    id: nextJobId(),
    kind: 'vehicles',
    fileName: 'vehicles_2026-09-01.csv',
    fileSizeBytes: 18432,
    state: 'completed',
    startedAt: '2026-09-01T09:12:00.000Z',
    finishedAt: '2026-09-01T09:12:04.000Z',
    isDemo: false,
    counts: { ...emptyCounts, totalRecords: 40, validRecords: 40, vehiclesProcessed: 40 },
    issues: [],
  });

  jobs.push({
    id: nextJobId(),
    kind: 'vehicles',
    fileName: 'vehicles_fleet_update.csv',
    fileSizeBytes: 3120,
    state: 'completed_with_warnings',
    startedAt: '2026-10-05T14:03:00.000Z',
    finishedAt: '2026-10-05T14:03:03.000Z',
    isDemo: false,
    counts: { ...emptyCounts, totalRecords: 12, validRecords: 10, duplicateRecords: 1, invalidRecords: 1, vehiclesProcessed: 10 },
    issues: [
      { id: 'ISS-0001', severity: 'warning', line: 4, message: 'License plate already exists on another vehicle. Row skipped.' },
      { id: 'ISS-0002', severity: 'error', line: 9, message: 'Axle count must be between 2 and 5 (got 6). Row rejected.' },
    ],
  });

  jobs.push({
    id: nextJobId(),
    kind: 'gps',
    fileName: 'gps_2026-09-28_partial.parquet',
    fileSizeBytes: 9874112,
    state: 'failed',
    startedAt: '2026-09-28T16:45:00.000Z',
    finishedAt: '2026-09-28T16:45:09.000Z',
    isDemo: false,
    counts: emptyCounts,
    issues: [
      { id: 'ISS-0003', severity: 'error', line: null, message: "Parquet schema mismatch: column 'ts_utc' is missing. No records were loaded." },
    ],
  });

  GPS_WINDOWS.forEach(([from, to], windowIndex) => {
    const windowTrips = trips.filter((trip) => trip.startTime.slice(0, 10) >= from && trip.startTime.slice(0, 10) <= to);
    const tripIds = new Set(windowTrips.map((trip) => trip.id));
    const windowTolls = tolls.filter((toll) => tripIds.has(toll.tripId));
    const totalRecords = windowTrips.reduce((sum, trip) => sum + trip.route.length, 0);
    const invalidRecords = windowTrips.reduce((sum, trip) => sum + trip.invalidPoints, 0);
    const duplicateRecords = windowTrips.reduce((sum, trip) => sum + trip.duplicatePoints, 0);
    const issues: ImportJob['issues'] =
      invalidRecords > 0
        ? [
            {
              id: `ISS-${pad(10 + windowIndex, 4)}`,
              severity: 'warning',
              line: null,
              message: `${invalidRecords} GPS points had out-of-range coordinates and were excluded.`,
            },
          ]
        : [];
    const state: ImportState = issues.length ? 'completed_with_warnings' : 'completed';

    jobs.push({
      id: nextJobId(),
      kind: 'gps',
      fileName: `gps_${from}_to_${to}.parquet`,
      fileSizeBytes: 38_000_000 + windowIndex * 1_317_000,
      state,
      startedAt: `${to}T23:30:00.000Z`,
      finishedAt: `${to}T23:34:00.000Z`,
      isDemo: false,
      counts: {
        totalRecords,
        validRecords: totalRecords - invalidRecords - duplicateRecords,
        duplicateRecords,
        invalidRecords,
        vehiclesProcessed: new Set(windowTrips.map((trip) => trip.vehicleId)).size,
        tripsCreated: windowTrips.length,
        tollsGenerated: windowTolls.length,
        failedJobs: windowTrips.filter((trip) => trip.status === 'processing_failed').length,
      },
      issues,
    });
  });

  return jobs;
}

export function buildMockDataset(): MockDataset {
  const random = createRandom(SEED);
  const vehicles = buildVehicles();
  const drafts = Array.from({ length: TRIP_COUNT }, () => draftTrip(vehicles, random)).sort(
    (a, b) => a.startMs - b.startMs,
  );

  let tollSequence = 0;
  const nextTollId = () => `TLL-${pad(++tollSequence, 6)}`;
  const trips: TripRecord[] = [];
  const tolls: MockToll[] = [];

  drafts.forEach((draft, index) => {
    const built = materializeTrip(draft, `TRP-${pad(index + 1, 4)}`, random, nextTollId);
    trips.push(built.trip);
    tolls.push(...built.tolls);
  });

  return { vehicles, trips, tolls, imports: buildImports(trips, tolls) };
}

export function gpsIssueFor(trip: Trip): GpsIssueType {
  if (trip.gapCount > 0) return 'GPS gap';
  if (trip.invalidPoints > 0) return 'Invalid coordinates';
  if (trip.duplicatePoints > 0) return 'Duplicate points';
  return 'None';
}

export function tollTypeOf(facilityId: string): TollType | undefined {
  return FACILITY_BY_ID.get(facilityId)?.tollType;
}

export type { DetectionSource, RouteVariant, Corridor, FlagKind };
