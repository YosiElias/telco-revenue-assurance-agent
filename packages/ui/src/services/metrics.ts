import { apiFetch, apiRoutes } from '@/api/client';
import { metricsSummarySchema } from '@/schemas/metrics';
import type { components } from '@/api/types';

export type MetricsSummary = components['schemas']['MetricsSummary'];

/** GET /api/v1/metrics/summary — latest completed run's summary (all null before any run). */
export function fetchMetricsSummary(): Promise<MetricsSummary> {
  return apiFetch(apiRoutes.metricsSummary, metricsSummarySchema);
}
