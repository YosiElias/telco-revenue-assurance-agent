import { useMetrics } from "../hooks/use-metrics";

function formatRate(value: number | null): string {
  return value === null ? "No data" : `${(value * 100).toFixed(1)}%`;
}

function formatNumber(value: number | null): string {
  return value === null ? "No data" : value.toFixed(2);
}

export default function Dashboard() {
  const { metricsQuery, scoringMutation } = useMetrics();
  const metrics = metricsQuery.data;
  const run = metrics?.run;
  const running = run?.status === "running" || scoringMutation.isPending;

  return (
    <main className="dashboard">
      <header>
        <div>
          <p className="eyebrow">Telco revenue assurance</p>
          <h1>Revenue assurance metrics</h1>
        </div>
        <button
          type="button"
          onClick={() => scoringMutation.mutate()}
          disabled={running}
          aria-busy={running}
        >
          {running ? "Scoring…" : "Run scoring"}
        </button>
      </header>

      <section aria-live="polite" className="status">
        {metricsQuery.isPending ? <p>Loading metrics…</p> : null}
        {metricsQuery.isError ? <p role="alert">Failed to load metrics.</p> : null}
        {metrics?.empty ? <p>No scoring results yet.</p> : null}
        {run?.status === "running" ? <p>Scoring run in progress.</p> : null}
        {run?.status === "failed" ? (
          <p role="alert">Scoring failed: {run.error_message}</p>
        ) : null}
        {run?.status === "failed" && !metrics?.empty ? (
          <p>Showing the last complete scoring run.</p>
        ) : null}
        {scoringMutation.isError ? (
          <p role="alert">Failed to start scoring: {scoringMutation.error.message}</p>
        ) : null}
      </section>

      <section className="metrics">
        <article>
          <span>Overall churn rate</span>
          <strong>{formatRate(metrics?.overall.churn_rate ?? null)}</strong>
        </article>
        <article>
          <span>Fraud count</span>
          <strong>{metrics?.overall.fraud_count ?? 0}</strong>
        </article>
        <article>
          <span>Average QoE</span>
          <strong>{formatNumber(metrics?.overall.average_qoe ?? null)}</strong>
        </article>
        <article>
          <span>Worst region</span>
          <strong>
            {metrics?.worst_region
              ? `${metrics.worst_region.region} (${formatNumber(
                  metrics.worst_region.average_qoe,
                )})`
              : "No data"}
          </strong>
        </article>
      </section>

      <section>
        <h2>Regional quality of experience</h2>
        {metrics?.regions.length ? (
          <table>
            <thead>
              <tr>
                <th>Region</th>
                <th>Average QoE</th>
                <th>Customers</th>
              </tr>
            </thead>
            <tbody>
              {metrics.regions.map((region) => (
                <tr key={region.region}>
                  <td>{region.region}</td>
                  <td>{region.average_qoe.toFixed(2)}</td>
                  <td>{region.customer_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>No regional metrics available.</p>
        )}
      </section>
    </main>
  );
}
