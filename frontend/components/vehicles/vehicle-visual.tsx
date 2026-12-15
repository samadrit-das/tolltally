'use client';

import { useId, useState, type CSSProperties } from 'react';
import { Label } from '@/components/ui/label';
import type { VehicleConfig } from '@/services/explorer-models';
import styles from './vehicle-visual.module.css';

function Body({ x, y, width, height, depth, tone }: { x: number; y: number; width: number; height: number; depth: number; tone: string }) {
  const dimensions = {
    '--width': `${width}px`, '--height': `${height}px`, '--depth': `${depth}px`, '--paint': tone, left: x, top: y,
  } as CSSProperties;
  return <div className={styles.body} style={dimensions}><i /><i /><i /><i /><i /></div>;
}

export function VehicleVisual({ vehicle }: { vehicle: VehicleConfig }) {
  const id = useId();
  const [angle, setAngle] = useState(-32);
  const type = vehicle.tollguru_type ?? vehicle.vehicle_type ?? '';
  const passenger = /auto|car|suv|van/i.test(type);
  const axleCount = vehicle.axle_count ?? (passenger ? 2 : 3);
  const articulated = !passenger && axleCount >= 5;
  const wheels = passenger ? [46, 190] : axleCount >= 6 ? [22, 81, 103, 195, 217, 239]
    : articulated ? [22, 84, 107, 216, 240] : axleCount === 4 ? [29, 64, 167, 204]
    : axleCount <= 2 ? [29, 196] : [29, 176, 204];
  const paint = passenger ? '#658db2' : articulated ? '#546abc' : '#3d8e84';

  return <figure className="min-w-0 rounded-2xl bg-soft-blue px-3 pb-4 sm:px-5">
    <div className={styles.stage} aria-hidden>
      <div className={styles.shadow} />
      <div className={styles.model} style={{ '--angle': `${angle}deg` } as CSSProperties}>
        {passenger ? <>
          <Body x={24} y={74} width={200} height={31} depth={68} tone={paint} />
          <Body x={66} y={49} width={107} height={30} depth={59} tone="#3b536e" />
          <Body x={66} y={46} width={107} height={5} depth={60} tone={paint} />
        </> : <>
          <Body x={4} y={89} width={articulated ? 253 : 229} height={15} depth={57} tone="#364453" />
          <Body x={9} y={54} width={67} height={45} depth={70} tone={paint} />
          <Body x={20} y={35} width={47} height={23} depth={64} tone="#37506a" />
          <Body x={20} y={31} width={49} height={6} depth={66} tone={paint} />
          <Body x={articulated ? 92 : 80} y={articulated ? 20 : 26} width={articulated ? 169 : 155} height={articulated ? 65 : 62} depth={76} tone={articulated ? '#8497d3' : '#75a99f'} />
        </>}
        {wheels.flatMap((x) => [-38, 38].map((depth) => <i key={`${x}-${depth}`} className={styles.wheel} style={{ left: x, transform: `translateZ(${depth}px)` }} />))}
      </div>
    </div>
    <figcaption className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-2 text-xs text-soft-blue-foreground">
      <span>{passenger ? 'Passenger vehicle' : articulated ? 'Heavy truck' : 'Truck'} illustration</span>
      <div className="flex items-center gap-2"><Label htmlFor={id} className="text-xs">View angle</Label><input id={id} className="w-24 accent-primary" type="range" min={-55} max={36} value={angle} onChange={(event) => setAngle(Number(event.target.value))} /></div>
    </figcaption>
  </figure>;
}
