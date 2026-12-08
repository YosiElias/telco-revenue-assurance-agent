import { AlertTriangle, RotateCw } from 'lucide-react';

import { ApiError } from '@/api/client';
import { Button } from '@/components/ui/button';
import { errorMessage } from '@/lib/errors';

/**
 * Error state for a query or mutation. 503 UPSTREAM_UNAVAILABLE renders as
 * retryable (the contract's only retryable failure) with a Retry control;
 * every other failure renders its message without a retry affordance.
 */
export function ErrorBanner({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const retryable = error instanceof ApiError && error.retryable;
  return (
    <div
      role="alert"
      className="flex flex-col gap-2 rounded-md border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive-foreground"
    >
      <span className="flex items-center gap-2 font-medium">
        <AlertTriangle aria-hidden="true" className="size-4" />
        {retryable ? 'The service is temporarily unavailable.' : 'The request failed.'}
      </span>
      <span className="text-muted-foreground">{errorMessage(error)}</span>
      {retryable && onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry} className="self-start">
          <RotateCw aria-hidden="true" />
          Retry
        </Button>
      )}
    </div>
  );
}
