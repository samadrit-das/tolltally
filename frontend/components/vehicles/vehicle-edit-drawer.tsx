'use client';

import { useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import useSWR from 'swr';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { DataState } from '@/components/shared/data-state';
import { refreshAllData } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { explorerApi } from '@/services/http-api';
import { VEHICLE_CLASSES, type VehicleConfig, type VehiclePatch } from '@/services/explorer-models';

export function VehicleEditDrawer({ vehicleId, onClose }: { vehicleId: string; onClose: () => void }) {
  const [saving, setSaving] = useState(false);
  const config = useSWR(['vehicle-config-detail', vehicleId], () => explorerApi.vehicle(vehicleId));
  return (
    <Sheet open onOpenChange={(open) => { if (!open && !saving) onClose(); }}>
      <SheetContent className="w-full overflow-y-auto data-[side=right]:sm:max-w-md" showCloseButton={!saving}>
        <SheetHeader className="border-b px-6 py-5">
          <SheetTitle className="text-lg">Edit vehicle</SheetTitle>
          <SheetDescription>Update the configuration used for future toll calculations.</SheetDescription>
        </SheetHeader>
        <div className="flex flex-1 flex-col px-6 pb-6">
          <DataState data={config.data} error={config.error} onRetry={() => void config.mutate()} loadingLabel="Loading vehicle configuration">
            {(vehicle) => <VehicleEditForm key={vehicleId} vehicle={vehicle} saving={saving} onSaving={setSaving} onClose={onClose} />}
          </DataState>
        </div>
      </SheetContent>
    </Sheet>
  );
}

function VehicleEditForm({ vehicle, saving, onSaving, onClose }: { vehicle: VehicleConfig; saving: boolean; onSaving: (saving: boolean) => void; onClose: () => void }) {
  const originalName = vehicle.name ?? vehicle.vehicle_name ?? '';
  const originalClass = VEHICLE_CLASSES.find((option) => option.value === vehicle.tollguru_type);
  const [name, setName] = useState(originalName);
  const [kind, setKind] = useState<string>(originalClass?.value ?? '');
  const [plate, setPlate] = useState(vehicle.license_plate ?? '');
  const [description, setDescription] = useState(vehicle.description ?? '');
  const [error, setError] = useState<string>();
  const selectedClass = VEHICLE_CLASSES.find((option) => option.value === kind);
  const classChanged = Boolean(selectedClass && selectedClass.value !== originalClass?.value);
  const patch: VehiclePatch = {};
  if (classChanged && selectedClass) Object.assign(patch, { vehicle_type: selectedClass.value, axle_count: selectedClass.axles });
  if (originalName !== name.trim()) patch.name = name.trim();
  if (vehicle.license_plate !== undefined && plate.trim() !== (vehicle.license_plate ?? '')) patch.license_plate = plate.trim();
  if (vehicle.description !== undefined && description.trim() !== (vehicle.description ?? '')) patch.description = description.trim();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (patch.name === '') {
      setError('Enter a vehicle name.');
      return;
    }
    onSaving(true);
    setError(undefined);
    try {
      await explorerApi.patchVehicle(vehicle.vehicle_id, patch);
      await refreshAllData();
      toast.success(classChanged ? 'Vehicle updated. Review historical pricing in its trip history.' : 'Vehicle updated.');
      onClose();
    } catch (cause) {
      const message = getErrorMessage(cause, 'Could not save vehicle changes.');
      setError(message);
      toast.error(message);
    } finally {
      onSaving(false);
    }
  }

  return (
        <form onSubmit={(event) => void submit(event)} className="flex flex-1 flex-col gap-5">
          <fieldset disabled={saving} className="grid gap-5">
            <div className="grid gap-2"><Label htmlFor="vehicle-config-id">Vehicle ID</Label><Input id="vehicle-config-id" className="bg-muted font-mono" value={vehicle.vehicle_id} readOnly /></div>
            <div className="grid gap-2"><Label htmlFor="vehicle-config-name">Vehicle name</Label><Input id="vehicle-config-name" maxLength={120} value={name} onChange={(event) => setName(event.target.value)} /></div>
            <div className="grid gap-3 sm:grid-cols-[1fr_6rem]">
              <div className="grid gap-2">
                <Label htmlFor="vehicle-config-class">TollGuru vehicle class</Label>
                <select id="vehicle-config-class" className={`${SELECT_CLASS} w-full`} value={kind} onChange={(event) => setKind(event.target.value)}>
                  {!originalClass && <option value="">{vehicle.vehicle_type ?? 'Select a class'}</option>}
                  {VEHICLE_CLASSES.map((option) => <option key={option.value} value={option.value}>{option.label} · {option.value}</option>)}
                </select>
              </div>
              <div className="grid gap-2"><Label htmlFor="vehicle-config-axles">Axles</Label><Input id="vehicle-config-axles" value={selectedClass?.axles ?? vehicle.axle_count ?? ''} className="bg-muted" readOnly /></div>
            </div>
            {vehicle.license_plate !== undefined && <div className="grid gap-2"><Label htmlFor="vehicle-config-plate">License plate</Label><Input id="vehicle-config-plate" maxLength={32} value={plate} onChange={(event) => setPlate(event.target.value)} /></div>}
            {vehicle.description !== undefined && <div className="grid gap-2"><Label htmlFor="vehicle-config-description">Description</Label><Textarea id="vehicle-config-description" maxLength={1000} value={description} onChange={(event) => setDescription(event.target.value)} /></div>}
            {classChanged && <p className="rounded-lg bg-soft-yellow p-3 text-soft-yellow-foreground">Trips priced with a previous class may need recalculation. Open a trip from Vehicle 360° to review and recalculate its tolls.</p>}
          </fieldset>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <div className="mt-auto flex justify-end gap-2 border-t pt-4">
            <Button type="button" variant="outline" disabled={saving} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={saving || Object.keys(patch).length === 0}>{saving ? 'Saving…' : 'Save changes'}</Button>
          </div>
        </form>
  );
}
