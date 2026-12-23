import { BASE_URL, pathWithQuery } from './http-api';

export type DateScope = { from?: string; to?: string };
export type Amount = string | number | null;
export type Page<T> = { items: T[]; total: number; page: number; limit: number };

export interface Run {
  run_id: string;
  stage?: string;
  status?: string;
  started_at?: string;
  completed_at?: string;
  error?: string;
  statistics?: { trip_count?: number; invoice_count?: number; toll_event_count?: number; unbilled_count?: number };
  pricing_summary?: { completed?: number; incomplete?: number };
  inputs?: Record<string, unknown>;
}

export interface Totals {
  invoice_count: number;
  billed: Amount;
  matched: number;
  no_gps: number;
  mismatch_count: number;
  mismatch_amount: Amount;
  unassigned_amount: Amount;
}

export interface Summary {
  run: Run;
  totals: Totals | null;
  statuses: { status: string; count: number }[];
  top_type: string | null;
}

export interface Invoice {
  record_id: string;
  transaction_id: string;
  unit_id: string | null;
  tag_no: string | null;
  toll_timestamp: string | null;
  posting_date: string | null;
  agency: string | null;
  entry_plaza: string | null;
  exit_plaza: string | null;
  billed_amount: Amount;
  calculated_amount: Amount;
  delta: Amount;
  status: string;
  match_reason: string | null;
  matched_trip_id: string | null;
  matched_toll_event_id: string | null;
  matched_plaza: string | null;
  match_time_difference_seconds: number | null;
}

export interface Trip {
  trip_id: string;
  vehicle_id: string;
  start: string;
  end: string;
  distance_km: number;
  gps_point_count: number;
  toll_event_count: number;
  calculated_cost: Amount;
  vehicle_class?: string;
  tollguru_type?: string;
  pricing_status?: string;
  pricing_reason?: string;
  reconciliation?: Totals;
}

export interface TollEvent {
  event_id: string;
  unit_id: string;
  trip_id: string;
  timestamp: string | null;
  plaza_name: string | null;
  agency: string | null;
  amount: Amount;
  currency: string | null;
  payment_method: string | null;
  vehicle_class: string | null;
  raw?: {
    lat?: number;
    lng?: number;
    tollAgencyAbbr?: string[];
    start?: { lat?: number; lng?: number; name?: string };
    end?: { lat?: number; lng?: number; name?: string };
  };
}

export interface Gap {
  gap_id: string;
  previous_timestamp: string;
  next_timestamp: string;
  duration_seconds: number;
  previous_coordinates: [number, number];
  next_coordinates: [number, number];
  possible_missed_toll: boolean;
  nearby_plaza_ids: string[];
}

export interface TripDetails {
  trip: Trip;
  invoices: Invoice[];
  events: TollEvent[];
  gaps: Gap[];
  gps: { lat: number; lng: number; timestamp: string }[];
}

export interface QualityRow {
  record_id: string;
  issue_type: string;
  unit_id?: string;
  reason?: string;
  disposition?: string;
  processing_timestamp?: string;
  source_date?: string;
}

export interface Quality extends Page<QualityRow> {
  counts: { issue_type: string; count: number }[];
  source_date_filtered: boolean;
}

export function fleetPath(id: string, resource: string) {
  return `/fleet/${encodeURIComponent(id)}/${resource}`;
}

export function exportUrl(id: string, scope: DateScope) {
  return BASE_URL + pathWithQuery(fleetPath(id, 'reconciliation.csv'), scope);
}

export function runHref(id: string, resource = '', scope: DateScope = {}, view?: string) {
  return pathWithQuery(`/tollmatch/${encodeURIComponent(id)}${resource}`, { ...scope, view });
}
