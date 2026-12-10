'use client';

import { useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import { SELECT_CLASS } from '@/components/shared/form-styles';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { refreshAllData } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { api } from '@/services/api';
import type { AxleCount, SizeClass, Vehicle, VehicleInput, VehicleType } from '@/types';

const VEHICLE_TYPES: VehicleType[] = ['Box Truck', 'Dump Truck', 'Flatbed', 'Tanker', 'Tractor-Trailer'];
const AXLE_COUNTS: AxleCount[] = [2, 3, 4, 5];
const SIZE_CLASSES: SizeClass[] = ['Class 6', 'Class 7', 'Class 8'];

interface VehicleFormDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  vehicle: Vehicle | null;
}

export function VehicleFormDialog({ open, onOpenChange, vehicle }: VehicleFormDialogProps) {
  const [form, setForm] = useState<VehicleInput>(() => toFormInput(vehicle));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const titleId = 'vehicle-form-title';

  function update(patch: Partial<VehicleInput>) {
    setForm((current) => ({ ...current, ...patch }));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form.name.trim()) {
      setError('Enter a name for this unit.');
      return;
    }
    if (!(form.lengthFt > 0)) {
      setError('Length must be greater than zero.');
      return;
    }

    const payload: VehicleInput = {
      ...form,
      name: form.name.trim(),
      licensePlate: form.licensePlate?.trim() || null,
      vin: form.vin?.trim() || null,
      transponderId: form.transponderId?.trim() || null,
    };

    setSaving(true);
    setError(null);
    try {
      if (vehicle) {
        await api.updateVehicle(vehicle.id, payload);
      } else {
        await api.createVehicle(payload);
      }
      await refreshAllData();
      toast.success(vehicle ? 'Vehicle updated.' : 'Vehicle added.');
      onOpenChange(false);
    } catch (saveError) {
      setError(getErrorMessage(saveError, 'Could not save this vehicle.'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-labelledby={titleId} className="sm:max-w-lg">
        <form onSubmit={(event) => void handleSubmit(event)} className="space-y-6">
          <DialogHeader>
            <DialogTitle id={titleId}>{vehicle ? 'Edit vehicle' : 'Add vehicle'}</DialogTitle>
            <DialogDescription>Axles and size class determine the toll rate applied to this unit.</DialogDescription>
          </DialogHeader>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-2 sm:col-span-2">
              <Label htmlFor="vehicle-name">Name</Label>
              <Input id="vehicle-name" value={form.name} onChange={(event) => update({ name: event.target.value })} required />
            </div>

            <div className="space-y-2">
              <Label htmlFor="vehicle-type">Vehicle type</Label>
              <select id="vehicle-type" className={SELECT_CLASS + ' w-full'} value={form.vehicleType} onChange={(event) => update({ vehicleType: event.target.value as VehicleType })}>
                {VEHICLE_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-2">
              <Label htmlFor="vehicle-axles">Axles</Label>
              <select id="vehicle-axles" className={SELECT_CLASS + ' w-full'} value={form.axles} onChange={(event) => update({ axles: Number(event.target.value) as AxleCount })}>
                {AXLE_COUNTS.map((axles) => (
                  <option key={axles} value={axles}>
                    {axles} axles
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-2">
              <Label htmlFor="vehicle-size">Size class</Label>
              <select id="vehicle-size" className={SELECT_CLASS + ' w-full'} value={form.sizeClass} onChange={(event) => update({ sizeClass: event.target.value as SizeClass })}>
                {SIZE_CLASSES.map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-2">
              <Label htmlFor="vehicle-length">Length (ft)</Label>
              <Input
                id="vehicle-length"
                type="number"
                min={1}
                step={0.5}
                value={form.lengthFt}
                onChange={(event) => update({ lengthFt: Number(event.target.value) })}
              />
            </div>

            <div className="space-y-2">
              <Label htmlFor="vehicle-plate">License plate</Label>
              <Input id="vehicle-plate" value={form.licensePlate ?? ''} onChange={(event) => update({ licensePlate: event.target.value })} />
            </div>

            <div className="space-y-2">
              <Label htmlFor="vehicle-vin">VIN</Label>
              <Input id="vehicle-vin" value={form.vin ?? ''} onChange={(event) => update({ vin: event.target.value })} />
            </div>

            <div className="space-y-2 sm:col-span-2">
              <Label htmlFor="vehicle-transponder">Transponder ID</Label>
              <Input id="vehicle-transponder" value={form.transponderId ?? ''} onChange={(event) => update({ transponderId: event.target.value })} />
            </div>

            <div className="flex items-center justify-between gap-3 sm:col-span-2">
              <div>
                <Label htmlFor="vehicle-active">Active</Label>
                <p className="text-sm text-muted-foreground">Inactive units stay in history but are excluded from new trips.</p>
              </div>
              <Switch id="vehicle-active" checked={form.active} onCheckedChange={(checked) => update({ active: checked })} />
            </div>
          </div>

          {error ? (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving}>
              {saving ? 'Saving…' : vehicle ? 'Save changes' : 'Add vehicle'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function toFormInput(vehicle: Vehicle | null): VehicleInput {
  if (!vehicle) {
    return {
      name: '',
      vehicleType: 'Box Truck',
      axles: 2,
      sizeClass: 'Class 6',
      lengthFt: 26,
      licensePlate: null,
      vin: null,
      transponderId: null,
      active: true,
    };
  }
  return {
    name: vehicle.name,
    vehicleType: vehicle.vehicleType,
    axles: vehicle.axles,
    sizeClass: vehicle.sizeClass,
    lengthFt: vehicle.lengthFt,
    licensePlate: vehicle.licensePlate,
    vin: vehicle.vin,
    transponderId: vehicle.transponderId,
    active: vehicle.active,
  };
}
