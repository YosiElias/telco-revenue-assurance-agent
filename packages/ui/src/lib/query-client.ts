import { QueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';

/**
 * The api-http contract allows clients to retry only 503 UPSTREAM_UNAVAILABLE
 * (with TanStack Query's exponential backoff), never a 4xx. Mutations are never
 * retried automatically: re-POSTing a chat turn starts a new turn and
 * re-triggering scoring enqueues another run, so a retry is always an explicit
 * user action.
 */
export function retryOnUnavailable(failureCount: number, error: unknown): boolean {
  return error instanceof ApiError && error.status === 503 && failureCount < 2;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: retryOnUnavailable },
      mutations: { retry: false },
    },
  });
}
