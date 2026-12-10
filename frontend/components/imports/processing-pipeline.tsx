'use client';

import { useState } from 'react';
import { toast } from 'sonner';
import { SectionCard } from '@/components/shared/ui-kit';
import { Button } from '@/components/ui/button';
import { refreshAllData } from '@/hooks/use-tolltally';
import { getErrorMessage } from '@/lib/errors';
import { api } from '@/services/api';
import type { PipelineProgress } from '@/types';

type PipelineStep = 'trips' | 'tolls';

const STEPS: Array<{ key: PipelineStep; label: string; description: string; run: (onProgress: (p: PipelineProgress) => void) => ReturnType<typeof api.processTrips> }> = [
  {
    key: 'trips',
    label: 'Build trips',
    description: 'Group GPS fixes into trips and flag gaps or invalid coordinates.',
    run: (onProgress) => api.processTrips(onProgress),
  },
  {
    key: 'tolls',
    label: 'Calculate tolls',
    description: 'Match trip route crossings to toll facilities and apply the unit rate.',
    run: (onProgress) => api.processTolls(onProgress),
  },
];

export function ProcessingPipeline() {
  const [running, setRunning] = useState<PipelineStep | null>(null);
  const [progress, setProgress] = useState<PipelineProgress | null>(null);

  async function runStep(step: (typeof STEPS)[number]) {
    setRunning(step.key);
    setProgress({ stepIndex: 0, step: step.label, percent: 0 });
    try {
      const result = await step.run(setProgress);
      toast.success(`${step.label} finished with ${result.job.counts.totalRecords} records.`);
      await refreshAllData();
    } catch (error) {
      toast.error(getErrorMessage(error, `${step.label} failed.`));
    } finally {
      setRunning(null);
      setProgress(null);
    }
  }

  return (
    <SectionCard title="Processing pipeline" description="Run these steps in order after importing GPS data.">
      <div className="space-y-6">
        <ol className="grid gap-4 md:grid-cols-2">
          {STEPS.map((step, index) => (
            <li key={step.key} className="space-y-3 rounded-lg border border-border p-4">
              <div className="flex items-start gap-3">
                <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-secondary text-sm font-semibold">
                  {index + 1}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="font-medium">{step.label}</p>
                  <p className="text-sm text-muted-foreground">{step.description}</p>
                </div>
              </div>
              <Button variant="outline" onClick={() => void runStep(step)} disabled={running !== null}>
                {running === step.key ? 'Running…' : `Run ${step.label.toLowerCase()}`}
              </Button>
            </li>
          ))}
        </ol>

        {progress ? (
          <div className="space-y-2" aria-live="polite">
            <div className="flex justify-between text-sm">
              <span>{progress.step}</span>
              <span className="tabular-nums text-muted-foreground">{Math.round(progress.percent)}%</span>
            </div>
            <div
              role="progressbar"
              aria-label={progress.step}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(progress.percent)}
              className="h-2 overflow-hidden rounded-full bg-secondary"
            >
              <div className="h-full rounded-full bg-primary transition-[width]" style={{ width: `${progress.percent}%` }} />
            </div>
          </div>
        ) : null}
      </div>
    </SectionCard>
  );
}
