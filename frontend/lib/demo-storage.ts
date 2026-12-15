import type { ImportJob, Vehicle } from '@/types';

export interface DemoState {
  version: 1;
  createdVehicles: Vehicle[];
  vehicleEdits: Record<string, Partial<Vehicle>>;
  resolvedTripIds: string[];
  bookmarkedTripIds: string[];
  importJobs: ImportJob[];
}

const STORAGE_KEY = 'tolltally.demo-state';

export function emptyDemoState(): DemoState {
  return { version: 1, createdVehicles: [], vehicleEdits: {}, resolvedTripIds: [], bookmarkedTripIds: [], importJobs: [] };
}

export function loadDemoState(): DemoState {
  if (typeof window === 'undefined') return emptyDemoState();
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return emptyDemoState();
    const parsed = JSON.parse(raw) as DemoState;
    return parsed.version === 1 ? { ...parsed, bookmarkedTripIds: parsed.bookmarkedTripIds ?? [] } : emptyDemoState();
  } catch {
    return emptyDemoState();
  }
}

export function saveDemoState(state: DemoState): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Storage can be full or disabled; the demo keeps working with in-memory changes.
  }
}

export function clearDemoState(): void {
  if (typeof window === 'undefined') return;
  window.localStorage.removeItem(STORAGE_KEY);
}
