import lookupTimeZone from '@photostructure/tz-lookup';
import type { Invoice, TollEvent } from '@/services/tollmatch-api';
import type { TollTransaction } from '@/types';

type TollLocation = { lat?: number | null; lng?: number | null };

const central = 'America/Chicago';
const eastern = 'America/New_York';
// Fallbacks for saved invoices without a timezone or location. Agencies spanning
// multiple zones require a confirmed plaza or its coordinates.
const agencyZones = new Map([
  ['ctrma', central], ['hctra', central], ['iltoll', central], ['kta', central], ['ntta', central], ['ota', central],
  ['deldot', eastern], ['drba', eastern], ['drjtbc', eastern], ['drpa', eastern], ['mdta', eastern],
  ['mdx', eastern], ['ncta', eastern], ['njtp', eastern], ['nysta', eastern], ['otc', eastern], ['panynj', eastern],
  ['ptc', eastern], ['riverlin', eastern], ['scnt', eastern], ['thea', eastern], ['vdot', eastern], ['wvpedta', eastern],
]);

const dateFormats = new Map<string, Intl.DateTimeFormat>();

export function locationTimeZone(location?: TollLocation): string | undefined {
  const { lat, lng } = location ?? {};
  if (typeof lat !== 'number' || typeof lng !== 'number' || !Number.isFinite(lat) || !Number.isFinite(lng) ||
    Math.abs(lat) > 90 || Math.abs(lng) > 180 || (lat === 0 && lng === 0)) return undefined;
  const timeZone = lookupTimeZone(lat, lng);
  return timeZone.startsWith('Etc/') ? undefined : timeZone;
}

export function invoiceTimeZone(invoice: Invoice): string | undefined {
  const agency = invoice.agency?.trim().toLowerCase() ?? '';
  const exit = invoice.exit_plaza?.trim().toUpperCase();
  const plaza = exit && exit !== '-' ? exit : invoice.entry_plaza?.trim().toUpperCase();
  const plazaZone = agency === 'itrcc' ? (plaza === 'EPT' ? 'America/Indiana/Indianapolis' : plaza === 'VAL' ? central : undefined) : undefined;
  return invoice.toll_timezone || plazaZone || locationTimeZone(invoice.matched_toll_location) || agencyZones.get(agency);
}

export function tollEventTimeZone(event: TollEvent): string | undefined {
  const agencies = [event.agency, ...(event.raw?.tollAgencyAbbr ?? [])];
  return locationTimeZone(event.raw?.end) || locationTimeZone(event.raw?.exit) ||
    locationTimeZone(event.distance_based ? undefined : event.raw) ||
    agencies.map((agency) => agencyZones.get(agency?.trim().toLowerCase() ?? '')).find(Boolean);
}

export function formatTollDateTime(timestamp: string | null, timeZone?: string): string {
  if (!timestamp || !Number.isFinite(Date.parse(timestamp))) return '—';
  if (!timeZone) return 'Local time unavailable';
  let formatter = dateFormats.get(timeZone);
  if (!formatter) {
    try {
      formatter = new Intl.DateTimeFormat('en-US', {
        timeZone, month: 'short', day: 'numeric', year: 'numeric',
        hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23', timeZoneName: 'short',
      });
    } catch {
      return 'Local time unavailable';
    }
    dateFormats.set(timeZone, formatter);
  }
  return formatter.format(new Date(timestamp));
}

export function formatTollTransactionTime(toll: TollTransaction): string {
  const chargeLocation = toll.exitTime && !toll.exitLocation ? undefined : toll.exitLocation ?? toll;
  return formatTollDateTime(toll.timestamp, locationTimeZone(chargeLocation));
}
