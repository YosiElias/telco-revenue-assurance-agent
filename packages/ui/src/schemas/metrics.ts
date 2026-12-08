import { z } from 'zod';

import type { components } from '@/api/types';

/** GET /api/v1/metrics/summary — dashboard summary metrics. */
export const regionQoeSchema = z
  .object({
    region: z.string(),
    avg_qoe: z.number(),
    customers_scored: z.number().int(),
  })
  .strict() satisfies z.ZodType<components['schemas']['RegionQoe']>;

export const metricsSummarySchema = z
  .object({
    run_id: z.string().uuid().nullable(),
    generated_at: z.string(),
    customers_scored: z.number().int().nullable(),
    transactions_scored: z.number().int().nullable(),
    overall_churn_rate: z.number().min(0).max(1).nullable(),
    fraud_count: z.number().int().nullable(),
    avg_qoe_by_region: z.array(regionQoeSchema).nullable(),
    worst_region: z.string().nullable(),
    revenue_at_risk: z.number().nullable(),
    total_revenue_scored: z.number().nullable(),
  })
  .strict() satisfies z.ZodType<components['schemas']['MetricsSummary']>;
