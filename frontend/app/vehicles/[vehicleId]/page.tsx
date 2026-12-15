import type { Metadata } from 'next';
import { VehicleProfileView } from '@/components/vehicles/vehicle-profile-view';

export const metadata: Metadata = { title: 'Vehicle 360°' };

export default async function VehicleProfilePage({ params }: { params: Promise<{ vehicleId: string }> }) {
  const { vehicleId } = await params;
  return <VehicleProfileView key={vehicleId} vehicleId={vehicleId} />;
}
