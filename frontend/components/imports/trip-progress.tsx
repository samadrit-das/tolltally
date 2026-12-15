import { Progress } from '@/components/ui/progress';
import { formatInteger } from '@/lib/format';
import type { ActiveImport } from '@/services/http-api';

export function TripProgress({ counts }: { counts: NonNullable<ActiveImport['detection']> }) {
  const { processed, total, detected, inserted, updated } = counts;
  return (
    <div className="space-y-2 tabular-nums">
      <Progress value={total ? processed / total * 100 : 0} aria-label="Vehicles processed" />
      <p role="status">
        {formatInteger(processed)} of {formatInteger(total)} vehicles processed
        <br />
        {formatInteger(detected)} trips detected · {formatInteger(inserted)} inserted · {formatInteger(updated)} updated
      </p>
    </div>
  );
}
