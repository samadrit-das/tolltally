import type { ImportResult } from '@/types';
import type { TollTallyAPI } from './contract';

const BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? '/api';

type QueryValue = string | number | boolean | null | undefined;

function toQuery(params: object): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params) as [string, QueryValue][]) {
    if (value === undefined || value === null || value === '' || value === 'all') continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, { headers: { Accept: 'application/json' }, ...init });
  if (!response.ok) throw new Error(`Request failed with status ${response.status}.`);
  return (await response.json()) as T;
}

async function requestBlob(path: string): Promise<Blob> {
  const response = await fetch(`${BASE_URL}${path}`);
  if (!response.ok) throw new Error(`Export failed with status ${response.status}.`);
  return response.blob();
}

function jsonBody(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  };
}

function upload(path: string, file: File): Promise<ImportResult> {
  const body = new FormData();
  body.append('file', file);
  return request<ImportResult>(path, { method: 'POST', body });
}

/** Methods without a confirmed backend endpoint fail loudly instead of guessing a route. */
function unconfirmed(method: string): never {
  throw new Error(`${method} has no confirmed backend endpoint yet.`);
}

export const httpApi: TollTallyAPI = {
  getSummary: (filters) => request(`/summary${toQuery(filters)}`),
  getTollTrends: (filters) => request(`/analytics/toll-trends${toQuery(filters)}`),
  getTollFrequency: (filters) => request(`/analytics/toll-frequency${toQuery(filters)}`),
  getExpenseDistribution: () => unconfirmed('getExpenseDistribution'),
  getVehicleRanking: () => unconfirmed('getVehicleRanking'),
  getFacilityActivity: () => unconfirmed('getFacilityActivity'),
  getHourlyCosts: () => unconfirmed('getHourlyCosts'),

  getVehicles: (filters = {}) => request(`/vehicles${toQuery(filters)}`),
  getVehicle: (id, filters = {}) => request(`/vehicles/${encodeURIComponent(id)}${toQuery(filters)}`),
  createVehicle: (data) => request(`/vehicles`, jsonBody('POST', data)),
  updateVehicle: (id, data) => request(`/vehicles/${encodeURIComponent(id)}`, jsonBody('PUT', data)),
  setVehicleStatus: () => unconfirmed('setVehicleStatus'),
  deleteVehicle: async (id) => {
    const response = await fetch(`${BASE_URL}/vehicles/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (!response.ok) throw new Error(`Delete failed with status ${response.status}.`);
  },

  getTrips: (filters = {}) => request(`/trips${toQuery(filters)}`),
  getTripSummary: () => unconfirmed('getTripSummary'),
  getTrip: (id) => request(`/trips/${encodeURIComponent(id)}`),
  getFlaggedTrips: (filters = {}) => request(`/trips/flagged${toQuery(filters)}`),
  resolveFlaggedTrip: () => unconfirmed('resolveFlaggedTrip'),

  getTolls: (filters = {}) => request(`/tolls${toQuery(filters)}`),
  getTollSummary: () => unconfirmed('getTollSummary'),
  getToll: (id) => request(`/tolls/${encodeURIComponent(id)}`),

  getImportStatus: () => request('/imports'),
  importVehicles: (file) => upload('/imports/vehicles', file),
  importGps: (file) => upload('/imports/gps', file),
  processTrips: () => request('/processing/trips', { method: 'POST' }),
  processTolls: () => request('/processing/tolls', { method: 'POST' }),

  getExpensiveRoads: (filters) => request(`/intelligence/expensive-roads${toQuery(filters)}`),
  getGpsHealth: (filters = {}) => request(`/intelligence/gps-health${toQuery(filters)}`),
  getCostPerKm: (filters = {}) => request(`/intelligence/cost-per-km${toQuery(filters)}`),
  getRecurringRoutes: (filters = {}) => request(`/intelligence/recurring-routes${toQuery(filters)}`),
  getSavingsOpportunities: (filters = {}) => request(`/intelligence/savings${toQuery(filters)}`),

  getDailyVehicleSummary: () => unconfirmed('getDailyVehicleSummary'),
  exportTrips: (filters = {}) => requestBlob(`/exports/trips${toQuery(filters)}`),
  exportTolls: (filters = {}) => requestBlob(`/exports/tolls${toQuery(filters)}`),
  exportDailySummary: (filters = {}) => requestBlob(`/exports/daily-summary${toQuery(filters)}`),

  resetDemoData: () => unconfirmed('resetDemoData'),
};
