import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import Dashboard from "./dashboard";
import type { Metrics, ScoringRun } from "../services/api";

const fetchMetrics = vi.hoisted(() => vi.fn());
const startScoringRun = vi.hoisted(() => vi.fn());

vi.mock("../services/api", () => ({
  fetchMetrics: (...arguments_: unknown[]) => fetchMetrics(...arguments_),
  startScoringRun: (...arguments_: unknown[]) => startScoringRun(...arguments_),
}));

function run(status: ScoringRun["status"], message?: string): ScoringRun {
  return {
    id: "run-id",
    status,
    started_at: "2026-01-01T00:00:00Z",
    completed_at: status === "running" ? null : "2026-01-01T00:01:00Z",
    customer_count: 2,
    transaction_count: 2,
    churn_prediction_count: 2,
    fraud_prediction_count: 2,
    qoe_prediction_count: 2,
    fraud_count: 1,
    error_message: message ?? null,
  };
}

function metrics(options: Partial<Metrics> = {}): Metrics {
  return {
    run: run("completed"),
    overall: { churn_rate: 0.5, fraud_count: 1, average_qoe: 6 },
    regions: [
      { region: "north", average_qoe: 4, customer_count: 1 },
      { region: "south", average_qoe: 8, customer_count: 1 },
    ],
    worst_region: { region: "north", average_qoe: 4, customer_count: 1 },
    empty: false,
    ...options,
  };
}

function renderDashboard() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <Dashboard />
    </QueryClientProvider>,
  );
}

describe("Dashboard", () => {
  it("shows the loading and empty states", async () => {
    let resolveMetrics: (value: Metrics) => void = () => undefined;
    fetchMetrics.mockReturnValue(
      new Promise<Metrics>((resolve) => {
        resolveMetrics = resolve;
      }),
    );
    renderDashboard();
    expect(screen.getByText("Loading metrics…")).toBeInTheDocument();

    resolveMetrics(
      metrics({
        run: null,
        overall: { churn_rate: null, fraud_count: 0, average_qoe: null },
        regions: [],
        worst_region: null,
        empty: true,
      }),
    );
    expect(await screen.findByText("No scoring results yet.")).toBeInTheDocument();
    expect(screen.getAllByText("No data")).toHaveLength(3);
  });

  it("displays metrics and refreshes after a successful run", async () => {
    fetchMetrics
      .mockResolvedValueOnce(metrics())
      .mockResolvedValueOnce(
        metrics({
          overall: { churn_rate: 0.75, fraud_count: 2, average_qoe: 5 },
        }),
      );
    startScoringRun.mockResolvedValue(run("completed"));
    renderDashboard();

    expect(await screen.findByText("50.0%")).toBeInTheDocument();
    expect(screen.getByText("north (4.00)")).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole("button", { name: "Run scoring" }));

    await waitFor(() => expect(fetchMetrics.mock.calls.length).toBeGreaterThanOrEqual(2));
    expect(await screen.findByText("75.0%")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("shows in-progress state", async () => {
    fetchMetrics.mockResolvedValue(metrics({ run: run("running") }));
    renderDashboard();

    expect(await screen.findByText("Scoring run in progress.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scoring…" })).toBeDisabled();
  });

  it("keeps complete metrics visible when a later run fails", async () => {
    fetchMetrics.mockResolvedValue(metrics({ run: run("failed", "QoE endpoint failed") }));
    renderDashboard();

    expect(await screen.findByText("Scoring failed: QoE endpoint failed")).toBeInTheDocument();
    expect(screen.getByText("Showing the last complete scoring run.")).toBeInTheDocument();
    expect(screen.getByText("50.0%")).toBeInTheDocument();
    expect(screen.getByText("north (4.00)")).toBeInTheDocument();
  });

  it("reports metric and scoring-start failures", async () => {
    fetchMetrics
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce(metrics());
    startScoringRun.mockRejectedValue(new Error("unauthorized"));
    renderDashboard();

    expect(await screen.findByText("Failed to load metrics.")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Run scoring" }));
    expect(await screen.findByText("Failed to start scoring: unauthorized")).toBeInTheDocument();
  });
});
