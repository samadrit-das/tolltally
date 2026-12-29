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

export const runSelectorPath = '/tollmatch/fleets?limit=50';

export function defaultRun(runs: Run[] = []) {
  return runs.find((run) => run.status === 'completed' || run.stage === 'completed') ?? runs[0];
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

export const matchTypes = [
  { key: 'duplicate', label: 'Duplicates', tone: 'peach' },
  { key: 'gps-rate', label: 'GPS+Rate Match', tone: 'mint' },
  { key: 'max-toll', label: 'Max tolls', tone: 'peach' },
  { key: 'misread', label: 'Misreads', tone: 'pink' },
  { key: 'non-optimal-tag', label: 'Non optimal tag', tone: 'yellow' },
  { key: 'plate-overcharge', label: 'Plate overcharge', tone: 'peach' },
  { key: 'rate', label: 'Rate Match', tone: 'blue' },
  { key: 'overpaid', label: 'Toll overpaid', tone: 'peach' },
  { key: 'refund', label: 'Toll refund', tone: 'mint' },
  { key: 'unassigned', label: 'Unassigned tolls', tone: 'lavender' },
  { key: 'unmatched', label: 'Unmatched tolls', tone: 'pink' },
  { key: 'violation', label: 'Violations', tone: 'pink' },
  { key: 'no-gps', label: 'No GPS', tone: 'neutral' },
  { key: 'review', label: 'Needs review', tone: 'neutral' },
  { key: 'off-policy', label: 'Off-policy tolls', tone: 'yellow' },
  { key: 'express-overcharge', label: 'Express lane overcharges', tone: 'peach' },
  { key: 'misclassification', label: 'Misclassification', tone: 'pink' },
  { key: 'potential-misuse', label: 'Potential misuse', tone: 'yellow' },
  { key: 'other', label: 'Other', tone: 'neutral' },
] as const;

export type MatchType = typeof matchTypes[number]['key'];

type ComparisonTotals = {
  invoice_count: number;
  billed: Amount;
  expected: Amount;
  priced_count: number;
  overpaid: Amount;
  refunds: Amount;
};

export function tollsOverpaid(totals: Pick<ComparisonTotals, 'billed' | 'expected' | 'priced_count'> | null) {
  if (!totals?.priced_count || totals.billed == null || totals.expected == null) return null;
  return Number(totals.billed) - Number(totals.expected);
}

export interface Insights {
  totals: (ComparisonTotals & { above_expected_count?: number }) | null;
  vehicle_count: number;
  matched_count: number;
  linked_count: number;
  types: { type: MatchType; count: number; billed?: Amount }[];
  trend: (Pick<ComparisonTotals, 'billed' | 'expected' | 'priced_count'> & { date: string; billed_total?: Amount })[];
  cost_centers?: { total: Amount; named_count: number; items: { name: string; amount: Amount }[] } | null;
  top_units?: { unit_id: string; billed: Amount; mismatch_amount: Amount }[];
}

export interface UnitMatchGroup extends ComparisonTotals {
  type: MatchType;
  unit_id: string | null;
  unit_name?: string;
}

export interface Plaza {
  name: string;
  agency: string;
  lat: number;
  lng: number;
  count: number;
}

export interface Invoice {
  record_id: string;
  transaction_id: string;
  unit_id: string | null;
  tag_no: string | null;
  toll_timestamp: string | null;
  toll_timezone?: string | null;
  official_rate_status?: string | null;
  official_tag_rate?: Amount;
  official_plate_rate?: Amount;
  official_rate?: Amount;
  official_rate_delta?: Amount;
  official_rate_sources?: string | null;
  matched_toll_location?: { lat: number; lng: number };
  posting_date: string | null;
  agency: string | null;
  entry_plaza: string | null;
  exit_plaza: string | null;
  billed_amount: Amount;
  calculated_amount: Amount;
  delta: Amount;
  status: string;
  match_reason: string | null;
  match_type?: MatchType;
  gps_confirmed?: boolean;
  invoice_payment_method?: 'tag' | 'plate' | null;
  tag_rate?: Amount;
  plate_rate?: Amount;
  matched_trip_id: string | null;
  covering_trip_id?: string;
  trip_context_ambiguous?: boolean;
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
  distance_based?: boolean;
  raw?: {
    lat?: number;
    lng?: number;
    tollAgencyAbbr?: string[];
    start?: { lat?: number; lng?: number; name?: string };
    end?: { lat?: number; lng?: number; name?: string };
    entry?: { lat?: number; lng?: number; name?: string };
    exit?: { lat?: number; lng?: number; name?: string };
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

export function matchTypesHref(id: string, scope: DateScope = {}, types: MatchType[] = []) {
  return pathWithQuery(`/tollmatch/${encodeURIComponent(id)}/match-types`, {
    ...scope, match_types: types.join(','),
  });
}

export function overviewHref(id?: string, scope: DateScope = {}) {
  return pathWithQuery('/tollmatch', { run: id, ...scope });
}
