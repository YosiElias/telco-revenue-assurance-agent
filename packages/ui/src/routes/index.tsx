import { createFileRoute } from '@tanstack/react-router';

import { DashboardView } from '@/components/dashboard/dashboard-view';

/** The dashboard surface: summary metrics, scoring triggers, run status. */
export const Route = createFileRoute('/')({
  component: DashboardView,
});
