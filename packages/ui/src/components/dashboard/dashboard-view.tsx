import { useQueryClient } from '@tanstack/react-query';
import { PlayCircle } from 'lucide-react';
import { useCallback, useState } from 'react';

import { ErrorBanner } from '@/components/error-banner';
import { QoeByRegionChart } from '@/components/dashboard/qoe-by-region-chart';
import { RunStatusPanel } from '@/components/dashboard/run-status-panel';
import { StatTile } from '@/components/dashboard/metric-cards';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { queryKeys } from '@/hooks/query-keys';
import { useMetricsSummary } from '@/hooks/use-metrics';
import { useScoringRuns, useTriggerScoringRun } from '@/hooks/use-scoring';
import { formatCount, formatDollars, formatPercent, formatTimestamp } from '@/lib/format';

const NO_DATA = '—';

/**
 * The analyst dashboard: summary metrics from the latest completed scoring
 * run, a trigger for on-demand scoring with live status, and average QoE by
 * region. All server state flows through TanStack Query hooks.
 */
export function DashboardView() {
  const metricsQuery = useMetricsSummary();
  const runsQuery = useScoringRuns();
  const triggerRun = useTriggerScoringRun();
  const queryClient = useQueryClient();
  const [triggeredRunId, setTriggeredRunId] = useState<string | null>(null);

  // Resume polling the most recent in-flight run after a page reload instead
  // of losing the handle returned by the trigger.
  const inFlightRunId =
    runsQuery.data?.find((run) => run.status === 'pending' || run.status === 'processing')
      ?.run_id ?? null;
  const activeRunId = triggeredRunId ?? inFlightRunId;

  const handleRunCompleted = useCallback(() => {
    // Results are queryable only once a run reaches completed, so this is
    // the moment the summary metrics can change.
    void queryClient.invalidateQueries({ queryKey: queryKeys.metrics });
    void queryClient.invalidateQueries({ queryKey: queryKeys.scoringRuns });
  }, [queryClient]);

  const summary = metricsQuery.data;
  const hasRun = summary !== undefined && summary.run_id !== null;

  return (
    <div className="flex flex-col gap-6">
      <section aria-label="Summary metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {metricsQuery.isPending && (
          <Card className="sm:col-span-2 xl:col-span-4">
            <CardContent className="p-5 text-sm text-muted-foreground">
              Loading summary metrics…
            </CardContent>
          </Card>
        )}
        {metricsQuery.isError && (
          <div className="sm:col-span-2 xl:col-span-4">
            <ErrorBanner error={metricsQuery.error} onRetry={() => void metricsQuery.refetch()} />
          </div>
        )}
        {summary && !hasRun && (
          <Card className="sm:col-span-2 xl:col-span-4">
            <CardContent className="p-5 text-sm text-muted-foreground">
              No completed scoring run yet. Trigger a scoring run below to populate the dashboard.
            </CardContent>
          </Card>
        )}
        {summary && hasRun && (
          <>
            <StatTile
              label="Churn rate"
              value={
                summary.overall_churn_rate !== null
                  ? formatPercent(summary.overall_churn_rate)
                  : NO_DATA
              }
              context={
                summary.customers_scored !== null
                  ? `of ${formatCount(summary.customers_scored)} customers scored`
                  : undefined
              }
            />
            <StatTile
              label="Fraud-flagged transactions"
              value={summary.fraud_count !== null ? formatCount(summary.fraud_count) : NO_DATA}
              context={
                summary.transactions_scored !== null
                  ? `of ${formatCount(summary.transactions_scored)} scored`
                  : undefined
              }
            />
            <StatTile
              label="Revenue at risk"
              value={
                summary.revenue_at_risk !== null ? formatDollars(summary.revenue_at_risk) : NO_DATA
              }
              context={
                summary.total_revenue_scored !== null
                  ? `of ${formatDollars(summary.total_revenue_scored)} scored`
                  : undefined
              }
            />
            <StatTile
              label="Worst region"
              value={summary.worst_region ?? NO_DATA}
              context="lowest average QoE"
            />
          </>
        )}
      </section>

      <div className="grid gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-3">
          <CardHeader>
            <CardTitle>Scoring runs</CardTitle>
            <CardDescription>
              Score the full customer store on demand: churn, fraud, and QoE predictions for every
              customer and transaction.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <Button
              onClick={() =>
                triggerRun.mutate(undefined, {
                  onSuccess: (created) => setTriggeredRunId(created.run_id),
                })
              }
              disabled={triggerRun.isPending || inFlightRunId !== null}
            >
              <PlayCircle aria-hidden="true" />
              {triggerRun.isPending ? 'Starting run…' : 'Run scoring'}
            </Button>
            {triggerRun.isError && <ErrorBanner error={triggerRun.error} />}
            {activeRunId && <RunStatusPanel runId={activeRunId} onCompleted={handleRunCompleted} />}
            {!activeRunId && !triggerRun.isError && (
              <p className="text-sm text-muted-foreground">
                {runsQuery.data && runsQuery.data.length > 0
                  ? 'No run in progress. The dashboard shows metrics from the latest completed run.'
                  : 'No scoring runs yet.'}
              </p>
            )}
          </CardContent>
        </Card>

        <div className="lg:col-span-2">
          {summary && hasRun && (
            <QoeByRegionChart
              regions={summary.avg_qoe_by_region}
              worstRegion={summary.worst_region}
            />
          )}
          {summary && hasRun && (
            <p className="mt-3 text-xs text-muted-foreground">
              Metrics from run <span className="font-mono">{summary.run_id?.slice(0, 8)}</span>,
              generated {formatTimestamp(summary.generated_at)}.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
