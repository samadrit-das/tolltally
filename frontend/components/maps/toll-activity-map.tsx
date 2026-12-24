'use client';

import { useEffect, useRef } from 'react';
import type { Map as LeafletMap } from 'leaflet';
import type { FacilityActivity } from '@/types';

const MIN_RADIUS = 6;
const RADIUS_SPAN = 14;

export function TollActivityMap({ facilities, countLabel = 'crossings' }: { facilities: FacilityActivity[]; countLabel?: string }) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let map: LeafletMap | undefined;
    let cancelled = false;

    async function render() {
      const L = await import('leaflet');
      if (cancelled || !containerRef.current) return;

      map = L.map(containerRef.current, { scrollWheelZoom: false }).setView([39, -92], 4);
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; OpenStreetMap contributors',
      }).addTo(map);

      const maxCount = Math.max(1, ...facilities.map((facility) => facility.tollCount));
      const bounds = L.latLngBounds([]);
      for (const facility of facilities) {
        const popup = document.createElement('div');
        const title = document.createElement('strong');
        title.textContent = facility.name;
        const detail = document.createElement('div');
        detail.textContent = [`${facility.tollCount} ${countLabel}`, facility.road].filter(Boolean).join(' · ');
        popup.append(title, detail);

        L.circleMarker([facility.lat, facility.lng], {
          radius: MIN_RADIUS + (facility.tollCount / maxCount) * RADIUS_SPAN,
          color: '#4f78c8',
          fillColor: '#7299e8',
          fillOpacity: 0.55,
          weight: 2,
        })
          .bindPopup(popup)
          .addTo(map);
        bounds.extend([facility.lat, facility.lng]);
      }
      if (facilities.length > 0) map.fitBounds(bounds, { padding: [24, 24] });
    }

    void render();
    return () => {
      cancelled = true;
      map?.remove();
    };
  }, [facilities, countLabel]);

  return (
    <div
      ref={containerRef}
      role="img"
      aria-label={`Map of toll facilities. Circle size reflects the number of ${countLabel}.`}
      className="h-80 w-full overflow-hidden rounded-lg border border-border"
    />
  );
}
