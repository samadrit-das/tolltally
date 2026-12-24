import type {
  DailyVehicleSummary,
  DateFilters,
  ExpenseSlice,
  FacilityActivity,
  FleetSummary,
  FrequencyPoint,
  GpsHealthReport,
  HourlyCost,
  ImportJob,
  ImportResult,
  PageResult,
  ProgressCallback,
  RecurringRoute,
  ReportFilters,
  RoadExpense,
  RoadFilters,
  SavingsOpportunity,
  Trip,
  TripDetails,
  TripFilters,
  TripSummary,
  TollFilters,
  TollSummary,
  TollTransaction,
  TrendFilters,
  TrendPoint,
  Vehicle,
  VehicleDetails,
  VehicleEfficiency,
  VehicleFilters,
  VehicleInput,
  VehicleRanking,
  VehicleSummary,
} from '@/types';

export type UploadProgressCallback = (percent: number | null) => void;

export interface TollTallyAPI {
  // Dashboard and analytics
  getSummary(filters: DateFilters): Promise<FleetSummary>;
  getLatestReportingDate(): Promise<string | null>;
  getTollTrends(filters: TrendFilters): Promise<TrendPoint[]>;
  getTollFrequency(filters: TrendFilters): Promise<FrequencyPoint[]>;
  getExpenseDistribution(filters: DateFilters): Promise<ExpenseSlice[]>;
  getVehicleRanking(filters: DateFilters & { limit?: number }): Promise<VehicleRanking[]>;
  getFacilityActivity(filters: DateFilters): Promise<FacilityActivity[]>;
  getHourlyCosts(filters: RoadFilters): Promise<HourlyCost[]>;

  // Vehicles
  getVehicles(filters?: VehicleFilters): Promise<VehicleSummary[]>;
  getVehicle(id: string, filters?: DateFilters): Promise<VehicleDetails>;
  createVehicle(data: VehicleInput): Promise<Vehicle>;
  updateVehicle(id: string, data: VehicleInput): Promise<Vehicle>;
  setVehicleStatus(id: string, active: boolean): Promise<Vehicle>;
  deleteVehicle(id: string): Promise<void>;

  // Trips
  getTrips(filters?: TripFilters): Promise<PageResult<Trip>>;
  getTripSummary(filters?: TripFilters): Promise<TripSummary>;
  getTrip(id: string): Promise<TripDetails>;
  setTripBookmark(id: string, bookmarked: boolean): Promise<{ bookmarked: boolean }>;
  getFlaggedTrips(filters?: DateFilters): Promise<Trip[]>;
  resolveFlaggedTrip(id: string): Promise<Trip>;

  // Toll transactions
  getTolls(filters?: TollFilters): Promise<PageResult<TollTransaction>>;
  getTollSummary(filters?: TollFilters): Promise<TollSummary>;
  getToll(id: string): Promise<TollTransaction>;

  // Imports and processing
  getImportStatus(): Promise<ImportJob[]>;
  importVehicles(file: File, onProgress?: UploadProgressCallback): Promise<ImportResult>;
  importGps(file: File, onProgress?: UploadProgressCallback): Promise<ImportResult>;
  processTrips(onProgress?: ProgressCallback): Promise<ImportResult>;
  processTolls(onProgress?: ProgressCallback): Promise<ImportResult>;

  // Toll intelligence
  getExpensiveRoads(filters: RoadFilters): Promise<RoadExpense[]>;
  getGpsHealth(filters?: DateFilters): Promise<GpsHealthReport[]>;
  getCostPerKm(filters?: DateFilters): Promise<VehicleEfficiency[]>;
  getRecurringRoutes(filters?: DateFilters): Promise<RecurringRoute[]>;
  getSavingsOpportunities(filters?: DateFilters): Promise<SavingsOpportunity[]>;

  // Reports and exports
  getDailyVehicleSummary(filters: ReportFilters): Promise<DailyVehicleSummary[]>;
  exportTrips(filters?: TripFilters): Promise<Blob>;
  exportTolls(filters?: TollFilters): Promise<Blob>;
  exportDailySummary(filters?: ReportFilters): Promise<Blob>;

  // Demo controls
  resetDemoData(): Promise<void>;
}
