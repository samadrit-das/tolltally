'use client';

import { Pencil, Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { ConfirmDialog } from '@/components/shared/confirm-dialog';
import { DataState } from '@/components/shared/data-state';
import { EmptyState, PageHeader, StatusBadge } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { refreshAllData, useVehicleConfig } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { api, isHttpMode } from '@/services/api';
import type { Vehicle, VehicleSummary } from '@/types';
import { VehicleFormDialog } from './vehicle-form-dialog';
import { LiveVehicleSettings } from './live-vehicle-settings';

export function VehicleSettingsView() {
  return isHttpMode ? <LiveVehicleSettings /> : <DemoVehicleSettings />;
}

function DemoVehicleSettings() {
  const vehicles = useVehicleConfig();
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Vehicle | null>(null);
  const [deleting, setDeleting] = useState<VehicleSummary | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  function openCreate() {
    setEditing(null);
    setFormOpen(true);
  }

  function openEdit(vehicle: Vehicle) {
    setEditing(vehicle);
    setFormOpen(true);
  }

  async function toggleActive(vehicle: VehicleSummary, active: boolean) {
    if (vehicle.origin === 'backend') return;
    setBusyId(vehicle.id);
    try {
      await api.setVehicleStatus(vehicle.id, active);
      await refreshAllData();
      toast.success(`${vehicle.name} is now ${active ? 'active' : 'inactive'}.`);
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not update this unit.'));
    } finally {
      setBusyId(null);
    }
  }

  async function confirmDelete() {
    if (!deleting) return;
    try {
      await api.deleteVehicle(deleting.id);
      await refreshAllData();
      toast.success(`${deleting.name} was removed.`);
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not delete this unit.'));
    } finally {
      setDeleting(null);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Vehicle Settings"
        description={isHttpMode ? "View vehicle configuration. Import a vehicle CSV to update the backend." : "Configure each unit’s type, axles, size class, and transponder."}
        actions={isHttpMode ? undefined : (
          <Button onClick={openCreate}>
            <Plus aria-hidden />
            Add vehicle
          </Button>
        )}
      />

      <DataState data={vehicles.data} error={vehicles.error} onRetry={() => void vehicles.mutate()} rows={6} loadingLabel="Loading vehicles">
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState title="No vehicles yet" description={isHttpMode ? "Import a vehicle CSV to get started." : "Add a vehicle or import a vehicle file to get started."} />
          ) : (
            <div className="overflow-x-auto rounded-xl border border-border bg-card surface-card">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Name</TableHead>
                    <TableHead>Type</TableHead>
                    <TableHead>Axles</TableHead>
                    <TableHead>Size</TableHead>
                    <TableHead>Plate</TableHead>
                    <TableHead>Transponder</TableHead>
                    <TableHead>Status</TableHead>
                    {!isHttpMode && <TableHead className="text-right">
                      <span className="sr-only">Actions</span>
                    </TableHead>}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((vehicle) => (
                    <TableRow key={vehicle.id}>
                      <TableCell className="font-medium">{vehicle.name}</TableCell>
                      <TableCell>{vehicle.vehicleType ?? '—'}</TableCell>
                      <TableCell>{vehicle.axles ?? '—'}</TableCell>
                      <TableCell>
                        {[vehicle.sizeClass, vehicle.lengthFt === null ? null : `${vehicle.lengthFt} ft`].filter(Boolean).join(' · ') || '—'}
                      </TableCell>
                      <TableCell>{vehicle.licensePlate ?? '—'}</TableCell>
                      <TableCell>{vehicle.transponderId ?? '—'}</TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          {vehicle.origin !== 'backend' && <Switch
                            checked={vehicle.active}
                            disabled={busyId === vehicle.id}
                            onCheckedChange={(checked) => void toggleActive(vehicle, checked)}
                            aria-label={`Active status for ${vehicle.name}`}
                          />}
                          <StatusBadge tone={vehicle.active ? 'mint' : 'yellow'}>{vehicle.active === null ? 'Unknown' : vehicle.active ? 'Active' : 'Inactive'}</StatusBadge>
                        </div>
                      </TableCell>
                      {!isHttpMode && vehicle.origin !== 'backend' && <TableCell>
                        <div className="flex justify-end gap-1">
                          <Button variant="ghost" size="icon-sm" aria-label={`Edit ${vehicle.name}`} onClick={() => openEdit(vehicle)}>
                            <Pencil aria-hidden />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Delete ${vehicle.name}`}
                            disabled={!vehicle.canDelete}
                            title={vehicle.canDelete ? undefined : 'Units with trips cannot be deleted. Deactivate instead.'}
                            onClick={() => setDeleting(vehicle)}
                          >
                            <Trash2 aria-hidden />
                          </Button>
                        </div>
                      </TableCell>}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )
        }
      </DataState>

      <VehicleFormDialog
        key={editing?.id ?? 'new'}
        open={formOpen}
        onOpenChange={setFormOpen}
        vehicle={editing}
      />

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={`Delete ${deleting?.name ?? 'vehicle'}?`}
        description="This removes the unit's configuration. Units with recorded trips cannot be deleted."
        confirmLabel="Delete vehicle"
        destructive
        onConfirm={() => void confirmDelete()}
      />
    </div>
  );
}
