import type { AxleCount, SizeClass, TollStatus, TollType, TripStatus, VehicleType } from '@/types';

export const CURRENCY = 'USD';

/** Window covered by the mock dataset (UTC days). Relative date presets anchor on DATA_END. */
export const DATA_START = '2026-09-30';
export const DATA_END = '2026-12-09';

export const HIGH_COST_TOLL_USD = 25;

export const VEHICLE_TYPES: VehicleType[] = ['Box Truck', 'Dump Truck', 'Flatbed', 'Tanker', 'Tractor-Trailer'];
export const AXLE_OPTIONS: AxleCount[] = [2, 3, 4, 5];

export const AXLE_MULTIPLIER: Record<AxleCount, number> = { 2: 1, 3: 1.5, 4: 2, 5: 2.5 };
export const SIZE_CLASS: Record<AxleCount, SizeClass> = { 2: 'Class 6', 3: 'Class 7', 4: 'Class 8', 5: 'Class 8' };
export const LENGTH_FT: Record<AxleCount, number> = { 2: 26, 3: 30, 4: 36, 5: 53 };

export const TOLL_TYPE_LABELS: Record<TollType, string> = {
  barrier: 'Barrier',
  ticket: 'Ticket',
  open_road: 'Open road',
  unknown: 'Unknown',
};

export const TRIP_STATUS_LABELS: Record<TripStatus, string> = {
  completed: 'Completed',
  detected: 'Detected',
  flagged: 'Flagged',
  processing_failed: 'Processing failed',
};

export const TOLL_STATUS_LABELS: Record<TollStatus, string> = {
  calculated: 'Calculated',
  uncertain: 'Uncertain',
};

export const PIPELINE_STEPS = [
  'File received',
  'Data validated',
  'GPS grouped by vehicle',
  'Trips identified',
  'Toll API processing',
  'Results saved',
  'Dashboard updated',
] as const;
