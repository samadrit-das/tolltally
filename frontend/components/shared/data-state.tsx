import type { ReactNode } from 'react';
import { ErrorState, LoadingBlock } from './ui-kit';

interface DataStateProps<T> {
  data: T | undefined;
  error: unknown;
  onRetry?: () => void;
  rows?: number;
  loadingLabel?: string;
  children: (data: T) => ReactNode;
}

/** Renders the error, loading, or ready state for one SWR result. */
export function DataState<T>({ data, error, onRetry, rows, loadingLabel, children }: DataStateProps<T>) {
  if (error) return <ErrorState error={error} onRetry={onRetry} />;
  if (data === undefined) return <LoadingBlock rows={rows} label={loadingLabel} />;
  return <>{children(data)}</>;
}
