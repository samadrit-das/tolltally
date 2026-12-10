import type { Metadata } from 'next';
import { VehicleSettingsView } from '@/components/vehicles/vehicle-settings-view';

export const metadata: Metadata = {
  title: 'Vehicle settings',
};

export default function VehiclesPage() {
  return <VehicleSettingsView />;
}
