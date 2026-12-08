/**
 * Stable query keys for every server-state query. Keys are hierarchical so a
 * mutation can invalidate a whole domain (['chat', 'sessions']) or one entry
 * (['chat', 'sessions', id]) without touching anything else.
 */
export const queryKeys = {
  metrics: ['metrics', 'summary'] as const,
  scoringRuns: ['scoring', 'runs'] as const,
  scoringRun: (runId: string) => ['scoring', 'runs', runId] as const,
  chatSessions: ['chat', 'sessions'] as const,
  chatSession: (sessionId: string) => ['chat', 'sessions', sessionId] as const,
};
