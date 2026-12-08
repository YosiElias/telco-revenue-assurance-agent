import { useQuery } from '@tanstack/react-query';

import { fetchMetricsSummary } from '@/services/metrics';
import { queryKeys } from './query-keys';

/** Dashboard summary metrics; TanStack Query retries 503s with backoff. */
export function useMetricsSummary() {
  return useQuery({ queryKey: queryKeys.metrics, queryFn: fetchMetricsSummary });
}
