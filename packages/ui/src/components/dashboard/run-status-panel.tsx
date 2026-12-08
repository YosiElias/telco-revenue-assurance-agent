import { CheckCircle2, Clock, Loader2, XCircle } from 'lucide-react';
import { useEffect, useRef } from 'react';

import type { components } from '@/api/types';
import { Badge } from '@/components/ui/badge';
import { Progress } from '@/components/ui/progress';
import { useScoringRun } from '@/hooks/use-scoring';
import { errorMessage } from '@/lib/errors';
import { formatCountExact, formatTimestamp } from '@/lib/format';

type ScoringRunDetail = components['schemas']['ScoringRunDetail'];

const STATUS_META: Record<
  ScoringRunDetail['status'],
  { label: string; badge: 'neutral' | 'success' | 'destructive'; pending: boolean }
> = {
  pending: { label: 'Queued', badge: 'neutral', pending: true },
  processing: { label: 'Processing', badge: 'neutral', pending: true },
  completed: { label: 'Completed', badge: 'success', pending: false },
  failed: { label: 'Failed', badge: 'destructive', pending: false },
};

/**
 * Status of one scoring run, polled while it is in flight. Fires
 * `onCompleted` exactly once per completed run so the dashboard can refresh
 * the summary metrics the run produced.
 */
export function RunStatusPanel({
  runId,
  onCompleted,
}: {
  runId: string;
  onCompleted?: () => void;
}) {
  const runQuery = useScoringRun(runId);
  const reportedRunRef = useRef<string | null>(null);
  const run = runQuery.data;

  useEffect(() => {
    if (run?.status !== 'completed') {
      return;
    }
    if (reportedRunRef.current === run.run_id) {
      return;
    }
    reportedRunRef.current = run.run_id;
    onCompleted?.();
  }, [run, onCompleted]);

  if (runQuery.isError) {
    return (
      <p className="text-sm text-destructive-foreground">
        Run status is unavailable: {errorMessage(runQuery.error)}
      </p>
    );
  }
  if (!run) {
    return <p className="text-sm text-muted-foreground">Loading run status…</p>;
  }

  const meta = STATUS_META[run.status];
  const progress =
    run.total_customers > 0 ? Math.round((run.processed_customers / run.total_customers) * 100) : 0;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2 text-sm">
        {meta.pending ? (
          <Loader2 aria-hidden="true" className="size-4 animate-spin text-muted-foreground" />
        ) : run.status === 'completed' ? (
          <CheckCircle2 aria-hidden="true" className="size-4 text-success-foreground" />
        ) : (
          <XCircle aria-hidden="true" className="size-4 text-destructive-foreground" />
        )}
        <Badge variant={meta.badge}>{meta.label}</Badge>
        <span className="text-muted-foreground">started {formatTimestamp(run.created_at)}</span>
      </div>
      {meta.pending && <Progress value={progress} aria-label="Scoring run progress" />}
      <p className="text-sm text-muted-foreground">
        {formatCountExact(run.processed_customers)} of {formatCountExact(run.total_customers)}{' '}
        customers scored
        {run.failed_customers > 0 && <> · {formatCountExact(run.failed_customers)} failed</>}
        {run.finished_at && <> · finished {formatTimestamp(run.finished_at)}</>}
      </p>
      {run.status === 'failed' && run.error && (
        <p className="text-sm text-destructive-foreground" role="alert">
          {run.error}
        </p>
      )}
      {meta.pending && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Clock aria-hidden="true" className="size-3.5" />
          Scoring runs take a while; this page keeps polling until the run completes.
        </p>
      )}
    </div>
  );
}
