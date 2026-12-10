export type VehicleType = 'Box Truck' | 'Dump Truck' | 'Flatbed' | 'Tanker' | 'Tractor-Trailer';
export type AxleCount = 2 | 3 | 4 | 5;
export type SizeClass = 'Class 6' | 'Class 7' | 'Class 8';
export type VehicleOrigin = 'seed' | 'csv' | 'manual';
export type TripStatus = 'completed' | 'flagged' | 'processing_failed';
export type GpsQuality = 'good' | 'fair' | 'poor';
export type TollType = 'barrier' | 'ticket' | 'open_road';
export type DetectionSource = 'GPS' | 'Transponder';
export type TollStatus = 'calculated' | 'uncertain';
export type Severity = 'none' | 'low' | 'medium' | 'high';
export type RouteConfidence = 'strong' | 'limited' | 'insufficient';
export type GpsIssueType = 'None' | 'GPS gap' | 'Invalid coordinates' | 'Duplicate points';
export type ImportKind = 'vehicles' | 'gps' | 'trips' | 'tolls';
export type ImportState = 'completed' | 'completed_with_warnings' | 'failed';
export type SortDirection = 'asc' | 'desc';
export type TrendGranularity = 'day' | 'week' | 'month';
export type Currency = 'USD';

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

export interface VehicleSummary extends Vehicle {
  totalTrips: number;
  totalDistanceKm: number;
  tollCount: number;
  tollExpense: number;
  costPerKm: number | null;
  lastTripAt: string | null;
  canDelete: boolean;
}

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
  id: string;
  vehicleId: string;
  originName: string;
  destinationName: string;
  startTime: string;
  endTime: string;
  durationMinutes: number;
  distanceKm: number;
  tollCount: number;
  tollCost: number;
  currency: Currency;
  status: TripStatus;
  gpsQuality: GpsQuality;
  invalidPoints: number;
  duplicatePoints: number;
  gapCount: number;
  maxGapMinutes: number;
  lastValidFixAt: string;
  flagReason: string | null;
}

export type TripSortKey = 'startTime' | 'tollCost' | 'distanceKm' | 'durationMinutes';

export interface TripFilters extends DateFilters, PageParams {
  vehicleId?: string;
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
  totalTollCost: number;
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
  detection: DetectionSource;
  entryName: string;
  exitName: string;
  timestamp: string;
  calculatedToll: number;
  currency: Currency;
  status: TollStatus;
  rates: TollRates;
  lat: number;
  lng: number;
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
  totalTollExpense: number;
  averageToll: number;
  highestToll: number;
  uncertainTolls: number;
  gpsTolls: number;
  barrierTolls: number;
  ticketTolls: number;
}

export interface FleetSummary {
  totalVehicles: number;
  activeVehicles: number;
  totalTrips: number;
  totalTolls: number;
  totalTollExpense: number;
  highCostTolls: number;
  averageTollPerTrip: number;
  flaggedTrips: number;
  currency: Currency;
}

export interface TrendFilters extends DateFilters {
  granularity?: TrendGranularity;
  vehicleId?: string;
}

export interface TrendPoint {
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
  axles: AxleCount;
  label: string;
  tollCount: number;
  tollExpense: number;
}

export interface VehicleRanking {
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
}

export interface GpsHealthReport {
  vehicleId: string;
  vehicleName: string;
  status: 'healthy' | 'warning';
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
  vehicleId: string;
  name: string;
  distanceKm: number;
  tollExpense: number;
  costPerKm: number;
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
  currency: Currency;
}

export interface VehicleDetails extends VehicleSummary {
  recentTrips: Trip[];
  topRoads: RoadExpense[];
  trend: TrendPoint[];
  gpsHealth: GpsHealthReport;
}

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
  fileSizeBytes: number;
  state: ImportState;
  startedAt: string;
  finishedAt: string;
  isDemo: boolean;
  counts: ImportCounts;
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
