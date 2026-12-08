import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { DashboardView } from '@/components/dashboard/dashboard-view';
import { apiRoutes } from '@/api/client';
import { apiStore } from '@/test/handlers';
import { server } from '@/test/setup';
import { renderWithQueryClient } from '@/test/render-with-query-client';

/**
 * Dashboard flows against the MSW contract mocks: the all-null state before
 * any completed run, populated summary metrics, the trigger -> poll ->
 * results lifecycle, and 503 rendered as retryable.
 */

test('renders summary metrics from the latest completed run', async () => {
  apiStore.seedCompletedRun();
  renderWithQueryClient(<DashboardView />);

  // Stat tiles (values from the contract's frozen examples).
  expect(await screen.findByText('26.4%')).toBeInTheDocument();
  expect(screen.getByText('5,231')).toBeInTheDocument();
  expect(screen.getByText('$1.5M')).toBeInTheDocument();
  // 'region-07' appears in the worst-region tile and the region table.
  expect(screen.getAllByText('region-07').length).toBeGreaterThanOrEqual(2);

  // The QoE-by-region chart's table view: every region value is readable
  // without hovering, and the worst region is named in text.
  const table = screen.getByRole('table');
  expect(within(table).getAllByText('region-07').length).toBeGreaterThan(0);
  expect(within(table).getByText('61.4')).toBeInTheDocument();
  expect(within(table).getByText('74.8')).toBeInTheDocument();
  expect(within(table).getByText('worst')).toBeInTheDocument();
  expect(
    screen.getByRole('img', { name: /bar chart of average qoe by region/i }),
  ).toBeInTheDocument();
});

test('renders the all-null state before any completed run', async () => {
  renderWithQueryClient(<DashboardView />);

  expect(
    await screen.findByText(/No completed scoring run yet. Trigger a scoring run below/i),
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Run scoring/i })).toBeEnabled();
  // No fabricated numbers in the empty state.
  expect(screen.queryByText('26.4%')).not.toBeInTheDocument();
});

test('triggers a scoring run, polls it to completion, and renders the results', async () => {
  const user = userEvent.setup();
  renderWithQueryClient(<DashboardView />);

  await user.click(await screen.findByRole('button', { name: /Run scoring/i }));

  // The run is enqueued and the status panel starts polling: the first poll
  // shows the run processing with partial progress.
  expect(await screen.findByText(/12,000 of 25,091 customers/i)).toBeInTheDocument();

  // The second poll (2s later) completes the run, which invalidates the
  // summary metrics.
  expect(await screen.findByText('Completed', {}, { timeout: 10_000 })).toBeInTheDocument();
  expect(await screen.findByText('26.4%', {}, { timeout: 10_000 })).toBeInTheDocument();
  expect(screen.getByText('5,231')).toBeInTheDocument();
  expect(screen.getAllByText('region-07').length).toBeGreaterThanOrEqual(2);

  // A completed run re-enables the trigger (re-triggering starts a new run).
  expect(await screen.findByRole('button', { name: /Run scoring/i })).toBeEnabled();
}, 20_000);

test('renders a 503 from the metrics endpoint as retryable', async () => {
  server.use(
    http.get(apiRoutes.metricsSummary, () =>
      HttpResponse.json(
        { code: 'UPSTREAM_UNAVAILABLE', message: 'Database unavailable', details: null },
        { status: 503 },
      ),
    ),
  );
  renderWithQueryClient(<DashboardView />);

  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('The service is temporarily unavailable.');
  expect(alert).toHaveTextContent('Database unavailable');
  expect(screen.getByRole('button', { name: /Retry/i })).toBeInTheDocument();
});
