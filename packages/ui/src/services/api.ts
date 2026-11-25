export type ScoringStatus = "running" | "completed" | "failed";

export interface ScoringRun {
  id: string;
  status: ScoringStatus;
  started_at: string;
  completed_at: string | null;
  customer_count: number;
  transaction_count: number;
  churn_prediction_count: number;
  fraud_prediction_count: number;
  qoe_prediction_count: number;
  fraud_count: number;
  error_message: string | null;
}

export interface RegionMetric {
  region: string;
  average_qoe: number;
  customer_count: number;
}

export interface Metrics {
  run: ScoringRun | null;
  overall: {
    churn_rate: number | null;
    fraud_count: number;
    average_qoe: number | null;
  };
  regions: RegionMetric[];
  worst_region: RegionMetric | null;
  empty: boolean;
}

async function request<T>(path: string, method: "GET" | "POST"): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
    },
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || `Request failed with HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export function fetchMetrics(): Promise<Metrics> {
  return request<Metrics>("/metrics", "GET");
}

export function startScoringRun(): Promise<ScoringRun> {
  return request<ScoringRun>("/scoring/runs", "POST");
}
