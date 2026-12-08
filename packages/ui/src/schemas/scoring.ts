import { z } from 'zod';

import type { components } from '@/api/types';

/** POST /api/v1/scoring/runs and the run-status endpoints. */
export const scoringRunStatusSchema = z.enum(['pending', 'processing', 'completed', 'failed']);

export const scoringRunCreatedSchema = z
  .object({
    run_id: z.string().uuid(),
    status: z.literal('pending'),
    created_at: z.string(),
  })
  .strict() satisfies z.ZodType<components['schemas']['ScoringRunCreated']>;

export const scoringRunSummarySchema = z
  .object({
    run_id: z.string().uuid(),
    status: scoringRunStatusSchema,
    created_at: z.string(),
    finished_at: z.string().nullable(),
  })
  .strict() satisfies z.ZodType<components['schemas']['ScoringRunSummary']>;

export const scoringRunDetailSchema = z
  .object({
    run_id: z.string().uuid(),
    status: scoringRunStatusSchema,
    created_at: z.string(),
    started_at: z.string().nullable(),
    finished_at: z.string().nullable(),
    total_customers: z.number().int(),
    processed_customers: z.number().int(),
    failed_customers: z.number().int(),
    error: z.string().nullable(),
  })
  .strict() satisfies z.ZodType<components['schemas']['ScoringRunDetail']>;
