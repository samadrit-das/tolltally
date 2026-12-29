'use client';

import { useEffect, useRef } from 'react';
import { formatCurrency } from '@/lib/format';
import { formatTollDateTime, locationTimeZone } from '@/lib/toll-time';
import type { Map as LeafletMap } from 'leaflet';
import type { GpsGap, GpsPoint, TollTransaction } from '@/types';

interface TripRouteMapProps {
  route: GpsPoint[];
  gaps: (GpsGap & { possibleMissedToll?: boolean })[];
  tolls: (Pick<TollTransaction, 'lat' | 'lng' | 'facilityName' | 'calculatedToll' | 'currency'> & { highlighted?: boolean })[];
  focusPoint?: GpsPoint;
}

export function TripRouteMap({ route, gaps, tolls, focusPoint }: TripRouteMapProps) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let map: LeafletMap | undefined;
    let cancelled = false;

    async function render() {
      const L = await import('leaflet');
      if (cancelled || !containerRef.current || route.length === 0) return;

      map = L.map(containerRef.current, { scrollWheelZoom: false });
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; OpenStreetMap contributors',
      }).addTo(map);

      const bounds = L.latLngBounds([]);
      // Split the trace at GPS gaps so the dashed gap segments are drawn, not interpolated as solid road.
      let segment: [number, number][] = [];
      const flush = () => {
        if (segment.length > 1) {
          L.polyline(segment, { color: '#4f78c8', weight: 4, opacity: 0.85 }).addTo(map!);
        } else if (segment.length === 1) {
          L.circleMarker(segment[0], { radius: 3, color: '#4f78c8', fillOpacity: 1 }).addTo(map!);
        }
        segment = [];
      };

      for (const point of route) {
        if (point.afterGap) {
          flush();
          const last = gaps.find((gap) => gap.endTime === point.timestamp);
          if (last) {
            L.polyline(
              [
                [last.from.lat, last.from.lng],
                [last.to.lat, last.to.lng],
              ],
              { color: '#c2364f', weight: 3, dashArray: '6 6' },
            ).addTo(map!);
          }
        }
        segment.push([point.lat, point.lng]);
        bounds.extend([point.lat, point.lng]);
      }
      flush();

      const first = route[0];
      const last = route[route.length - 1];
      L.circleMarker([first.lat, first.lng], { radius: 7, color: '#1f6b45', fillColor: '#5fb88e', fillOpacity: 1 })
        .bindTooltip('Start')
        .addTo(map);
      L.circleMarker([last.lat, last.lng], { radius: 7, color: '#243247', fillColor: '#243247', fillOpacity: 1 })
        .bindTooltip('End')
        .addTo(map);

      for (const toll of tolls) {
        if (toll.lat === null || toll.lng === null) continue;
        const tooltip = document.createElement('span');
        tooltip.textContent = `${toll.facilityName} · ${formatCurrency(toll.calculatedToll, toll.currency)}`;
        L.circleMarker([toll.lat, toll.lng], { radius: toll.highlighted ? 9 : 6, color: '#8a4410', fillColor: '#ef9d62', fillOpacity: 1, weight: toll.highlighted ? 4 : 2 })
          .bindTooltip(tooltip)
          .addTo(map);
        bounds.extend([toll.lat, toll.lng]);
      }

      for (const gap of gaps.filter((item) => item.possibleMissedToll)) {
        L.circleMarker([gap.to.lat, gap.to.lng], { radius: 8, color: '#c2364f', fillOpacity: 0.8 })
          .bindTooltip('GPS gap near a toll plaza')
          .addTo(map);
        bounds.extend([gap.to.lat, gap.to.lng]);
      }

      if (focusPoint) {
        L.circleMarker([focusPoint.lat, focusPoint.lng], { radius: 6, color: '#6e359c', fillColor: '#b894d8', fillOpacity: 1 })
          .bindTooltip(`GPS near invoice time · ${formatTollDateTime(focusPoint.timestamp, locationTimeZone(focusPoint))}`)
          .addTo(map);
      }

      map.fitBounds(bounds, { padding: [28, 28], maxZoom: 16 });
      const fullRoute = new L.Control({ position: 'topright' });
      fullRoute.onAdd = () => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = 'Full route';
        button.className = 'rounded border bg-card px-3 py-1.5 font-medium shadow';
        L.DomEvent.disableClickPropagation(button);
        button.addEventListener('click', () => map?.fitBounds(bounds, { padding: [28, 28], maxZoom: 16 }));
        return button;
      };
      fullRoute.addTo(map);
    }

    void render();
    return () => {
      cancelled = true;
      map?.remove();
    };
  }, [route, gaps, tolls, focusPoint]);

  return (
    <div
      ref={containerRef}
      role="region"
      aria-label="Trip route map. Dashed red segments mark GPS gaps and orange markers show toll plazas."
      className="relative isolate z-0 h-80 w-full overflow-hidden rounded-lg border border-border"
    />
  );
}
