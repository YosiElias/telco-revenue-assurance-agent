import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { fetchScoringRun, fetchScoringRuns, triggerScoringRun } from '@/services/scoring';
import { queryKeys } from './query-keys';

/** How often the dashboard polls an in-flight run (implementation freedom per the spec). */
export const SCORING_POLL_INTERVAL_MS = 2_000;

/** GET /api/v1/scoring/runs — the run history, most recent first. */
export function useScoringRuns() {
  return useQuery({ queryKey: queryKeys.scoringRuns, queryFn: fetchScoringRuns });
}

/**
 * POST /api/v1/scoring/runs — enqueue a run. Not retried automatically: a
 * second POST would enqueue a second run.
 */
export function useTriggerScoringRun() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: triggerScoringRun,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.scoringRuns });
    },
  });
}

/**
 * GET /api/v1/scoring/runs/{run_id} — poll one run while it is pending or
 * processing, and stop once it reaches a terminal state.
 */
export function useScoringRun(runId: string) {
  return useQuery({
    queryKey: queryKeys.scoringRun(runId),
    queryFn: () => fetchScoringRun(runId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === 'pending' || status === 'processing' ? SCORING_POLL_INTERVAL_MS : false;
    },
  });
}
