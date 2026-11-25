import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { fetchMetrics, startScoringRun, type Metrics } from "../services/api";

export const METRICS_QUERY_KEY = ["telco", "metrics"] as const;

export function useMetrics() {
  const queryClient = useQueryClient();
  const metricsQuery = useQuery({
    queryKey: METRICS_QUERY_KEY,
    queryFn: fetchMetrics,
    refetchInterval: (query) =>
      query.state.data?.run?.status === "running" ? 1000 : false,
  });
  const scoringMutation = useMutation({
    mutationFn: startScoringRun,
    onSuccess: (run) => {
      queryClient.setQueryData<Metrics>(METRICS_QUERY_KEY, (current) =>
        current === undefined ? current : { ...current, run },
      );
      void queryClient.invalidateQueries({ queryKey: METRICS_QUERY_KEY });
    },
  });

  return { metricsQuery, scoringMutation };
}
