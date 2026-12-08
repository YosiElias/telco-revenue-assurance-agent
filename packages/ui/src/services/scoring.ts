import { z } from 'zod';

import { apiFetch, apiRoutes } from '@/api/client';
import {
  scoringRunCreatedSchema,
  scoringRunDetailSchema,
  scoringRunSummarySchema,
} from '@/schemas/scoring';
import type { components } from '@/api/types';

export type ScoringRunCreated = components['schemas']['ScoringRunCreated'];
export type ScoringRunSummary = components['schemas']['ScoringRunSummary'];
export type ScoringRunDetail = components['schemas']['ScoringRunDetail'];

/** POST /api/v1/scoring/runs — enqueue a full-store scoring run (202 with the poll handle). */
export function triggerScoringRun(): Promise<ScoringRunCreated> {
  return apiFetch(apiRoutes.scoringRuns, scoringRunCreatedSchema, { method: 'POST' });
}

/** GET /api/v1/scoring/runs — runs, most recent first. */
export function fetchScoringRuns(): Promise<ScoringRunSummary[]> {
  return apiFetch(apiRoutes.scoringRuns, z.array(scoringRunSummarySchema));
}

/** GET /api/v1/scoring/runs/{run_id} — one run's status and progress. */
export function fetchScoringRun(runId: string): Promise<ScoringRunDetail> {
  return apiFetch(apiRoutes.scoringRun(runId), scoringRunDetailSchema);
}
