export type VehicleType = 'Box Truck' | 'Dump Truck' | 'Flatbed' | 'Tanker' | 'Tractor-Trailer';
export type AxleCount = 2 | 3 | 4 | 5;
export type SizeClass = 'Class 6' | 'Class 7' | 'Class 8';
export type VehicleOrigin = 'seed' | 'csv' | 'manual';
export type TripStatus = 'completed' | 'flagged' | 'processing_failed' | 'detected';
export type GpsQuality = 'good' | 'fair' | 'poor' | 'unknown';
export type TollType = 'barrier' | 'ticket' | 'open_road' | 'unknown';
export type DetectionSource = 'GPS' | 'Transponder';
export type TollStatus = 'calculated' | 'uncertain';
export type Severity = 'none' | 'low' | 'medium' | 'high';
export type RouteConfidence = 'strong' | 'limited' | 'insufficient';
export type GpsIssueType = 'None' | 'GPS gap' | 'Invalid coordinates' | 'Duplicate points';
export type ImportKind = 'vehicles' | 'gps' | 'trips' | 'tolls';
export type ImportState = 'processing' | 'completed' | 'completed_with_warnings' | 'partial' | 'failed';
export type SortDirection = 'asc' | 'desc';
export type TrendGranularity = 'day' | 'week' | 'month';
export type Currency = string;
export type CurrencyTotal = { currency: Currency; cost: number; toll_count?: number };
export type PricingField = 'minimum_toll_cost' | 'maximum_toll_cost' | 'express_lane_toll' | 'minimum_with_express' | 'maximum_with_express';
export type PricingScenario = { totals_by_currency: CurrencyTotal[]; known_trips: number; unknown_trips: number };
export type PricingScenarios = Partial<Record<PricingField, PricingScenario>>;

export interface Coordinates {
  lat: number;
  lng: number;
}

export interface DateFilters {
  /** Inclusive start day in YYYY-MM-DD (UTC). */
  from?: string;
  /** Inclusive end day in YYYY-MM-DD (UTC). */
  to?: string;
}

export interface PageParams {
  page?: number;
  pageSize?: number;
}

export interface PageResult<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
  pageCount: number;
}

export interface Vehicle {
  id: string;
  name: string;
  vehicleType: VehicleType;
  axles: AxleCount;
  sizeClass: SizeClass;
  lengthFt: number;
  licensePlate: string | null;
  vin: string | null;
  transponderId: string | null;
  active: boolean;
  origin: VehicleOrigin;
  createdAt: string;
}

export type VehicleInput = Pick<
  Vehicle,
  'name' | 'vehicleType' | 'axles' | 'sizeClass' | 'lengthFt' | 'licensePlate' | 'vin' | 'transponderId' | 'active'
>;

export interface VehicleFilters extends DateFilters {
  search?: string;
  vehicleType?: VehicleType | 'all';
  status?: 'active' | 'inactive' | 'all';
}

interface VehicleStats {
  totalTrips: number;
  totalDistanceKm: number;
  tollCount: number;
  tollExpense: number | null;
  currency?: Currency | null;
  costs?: CurrencyTotal[];
  costPerKm: number | null;
  lastTripAt: string | null;
  canDelete: boolean;
}

interface ImportedVehicle extends Omit<Vehicle, 'origin' | 'vehicleType' | 'axles' | 'sizeClass' | 'lengthFt' | 'active'> {
  origin: 'backend';
  vehicleType: string | null;
  axles: number | null;
  sizeClass: string | null;
  lengthFt: number | null;
  active: boolean | null;
}

export type VehicleSummary = (Vehicle | ImportedVehicle) & VehicleStats;

export interface GpsPoint extends Coordinates {
  timestamp: string;
  /** True for the first point recorded after a GPS gap. */
  afterGap: boolean;
}

export interface GpsGap {
  startTime: string;
  endTime: string;
  minutes: number;
  from: Coordinates;
  to: Coordinates;
}

export interface Trip {
  pricingScenarios?: PricingScenarios;
  id: string;
  vehicleId: string;
  originName: string;
  destinationName: string;
  startTime: string;
  endTime: string;
  durationMinutes: number;
  distanceKm: number;
  tollCount: number | null;
  tollCost: number | null;
  currency: Currency | null;
  costs?: CurrencyTotal[];
  status: TripStatus;
  gpsQuality: GpsQuality;
  invalidPoints: number;
  duplicatePoints: number;
  gapCount: number;
  maxGapMinutes: number;
  lastValidFixAt: string;
  flagReason: string | null;
  tripNumber?: number;
  bookmarked?: boolean;
  ticketSplitStatus?: 'complete' | 'pending' | 'needs_review';
  ticketSplitNote?: string | null;
  pricingStale?: boolean;
  pricedVehicleType?: string | null;
  priceRange?: { min: number; max: number; currency: Currency } | null;
  tollChargeRanges?: { min: number; max: number; currency: Currency }[];
}

export type TripSortKey = 'startTime' | 'tollCost' | 'distanceKm' | 'durationMinutes';

export interface TripFilters extends DateFilters, PageParams {
  vehicleId?: string;
  charged?: boolean;
  bookmarked?: boolean;
  status?: TripStatus | 'all';
  minCost?: number;
  maxCost?: number;
  search?: string;
  sortBy?: TripSortKey;
  sortDir?: SortDirection;
}

export interface TripSummary {
  totalTrips: number;
  totalDistanceKm: number;
  totalTollCost: number | null;
  currency?: Currency | null;
  costs?: CurrencyTotal[];
  flaggedTrips: number;
}

export interface TollRates {
  tag?: number;
  cash?: number;
  plate?: number;
  expressLane?: number;
}

export interface TollTransaction {
  id: string;
  tripId: string;
  vehicleId: string;
  facilityId: string;
  facilityName: string;
  road: string;
  tollType: TollType;
  detection: DetectionSource | null;
  entryName: string;
  exitName: string;
  timestamp: string | null;
  calculatedToll: number | null;
  currency: Currency | null;
  status: TollStatus;
  rates: TollRates;
  lat: number | null;
  lng: number | null;
  chargeBasis?: string | null;
  paymentRates?: Record<string, number>;
  entryTime?: string | null;
  exitTime?: string | null;
}

export interface TripDetails extends Trip {
  route: GpsPoint[];
  gaps: GpsGap[];
  tolls: TollTransaction[];
  warnings: string[];
}

export type TollSortKey = 'timestamp' | 'calculatedToll';

export interface TollFilters extends DateFilters, PageParams {
  vehicleId?: string;
  tripId?: string;
  road?: string;
  tollType?: TollType | 'all';
  detection?: DetectionSource | 'all';
  status?: TollStatus | 'all';
  search?: string;
  sortBy?: TollSortKey;
  sortDir?: SortDirection;
}

export interface TollSummary {
  totalTolls: number;
  totalTollExpense: number | null;
  averageToll: number | null;
  highestToll: number | null;
  currency?: Currency | null;
  costs?: CurrencyTotal[];
  uncertainTolls: number;
  gpsTolls: number;
  barrierTolls: number;
  ticketTolls: number;
}

export interface FleetSummary {
  pricingScenarios?: PricingScenarios;
  incompletePricingTrips?: number;
  tollTrips: number;
  gpsTollTotalUsd: number | null;
  totalVehicles: number;
  activeVehicles: number | null;
  totalTrips: number;
  totalTolls: number;
  totalTollExpense: number | null;
  costs?: CurrencyTotal[];
  highCostTolls: number;
  averageTollPerTrip: number | null;
  flaggedTrips: number;
  currency: Currency | null;
}

export interface TrendFilters extends DateFilters {
  granularity?: TrendGranularity;
  vehicleId?: string;
}

export interface TrendPoint {
  currency?: Currency;
  bucket: string;
  tripCount: number;
  tollCount: number;
  tollExpense: number;
}

export interface FrequencyPoint {
  date: string;
  tollCount: number;
}

export interface ExpenseSlice {
  axles: number | null;
  currency?: Currency;
  label: string;
  tollCount: number;
  tollExpense: number;
}

export interface VehicleRanking {
  currency?: Currency;
  vehicleId: string;
  name: string;
  tollExpense: number;
  trips: number;
}

export interface FacilityActivity {
  facilityId: string;
  name: string;
  road: string;
  lat: number;
  lng: number;
  tollCount: number;
  tollExpense: number;
}

export interface RoadFilters extends DateFilters {
  vehicleId?: string;
}

export interface RoadExpense {
  currency?: Currency;
  road: string;
  totalCost: number;
  crossings: number;
  averageCost: number;
  shareOfSpend: number;
  facilities: string[];
}

export interface HourlyCost {
  hour: number;
  tollCount: number;
  totalCost: number;
  costs?: CurrencyTotal[];
}

export interface GpsHealthReport {
  vehicleId: string;
  vehicleName: string;
  status: 'healthy' | 'warning' | 'unknown';
  issueType: GpsIssueType;
  severity: Severity;
  lastAvailableAt: string | null;
  gapCount: number;
  maxGapMinutes: number;
  invalidPoints: number;
  duplicatePoints: number;
  affectedTripIds: string[];
  explanation: string;
}

export interface VehicleEfficiency {
  currency?: Currency | null;
  costs?: CurrencyTotal[];
  vehicleId: string;
  name: string;
  distanceKm: number;
  tollExpense: number | null;
  costPerKm: number | null;
  trips: number;
}

export interface RecurringRoute {
  routeKey: string;
  originName: string;
  destinationName: string;
  axles: AxleCount;
  tripCount: number;
  vehicleIds: string[];
  averageCost: number;
  minCost: number;
  maxCost: number;
  potentialDifference: number;
  confidence: RouteConfidence;
  sampleTripIds: string[];
}

export interface SavingsOpportunity extends RecurringRoute {
  insight: string;
}

export interface DailyVehicleSummary {
  vehicleId: string;
  date: string;
  trips: number;
  tollCount: number;
  totalCost: number;
  currency: Currency | null;
}

export type VehicleDetails = VehicleSummary & {
  pricingScenarios?: PricingScenarios;
  recentTrips: Trip[];
  topRoads: RoadExpense[];
  trend: TrendPoint[];
  gpsHealth: GpsHealthReport;
};

export interface ImportCounts {
  totalRecords: number;
  validRecords: number;
  duplicateRecords: number;
  invalidRecords: number;
  vehiclesProcessed: number;
  tripsCreated: number;
  tollsGenerated: number;
  failedJobs: number;
}

export interface ImportIssue {
  id: string;
  severity: 'warning' | 'error';
  line: number | null;
  message: string;
}

export interface ImportJob {
  id: string;
  kind: ImportKind;
  fileName: string;
  fileSizeBytes: number | null;
  state: ImportState;
  startedAt: string;
  finishedAt: string | null;
  isDemo: boolean;
  counts: ImportCounts;
  storedCounts?: {
    inserted?: number; updated?: number; alreadyPresent?: number; writeErrors?: number;
    tripsDetected?: number; tripsInserted?: number; tripsUpdated?: number;
  };
  issues: ImportIssue[];
}

export interface ImportResult {
  job: ImportJob;
}

export interface PipelineProgress {
  stepIndex: number;
  step: string;
  percent: number;
}

export type ProgressCallback = (progress: PipelineProgress) => void;

export interface ReportFilters extends DateFilters {
  vehicleId?: string;
}

export interface DailyVehicleReportRow extends DailyVehicleSummary {}
