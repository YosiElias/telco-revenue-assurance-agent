import { QueryClientProvider } from '@tanstack/react-query';
import { Link, Outlet } from '@tanstack/react-router';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { createQueryClient } from '@/lib/query-client';

/**
 * The app chrome (nav between the two v1 surfaces) and the
 * QueryClientProvider every route renders inside. There are no auth or
 * persona guards — identity is a platform concern in front of the UI.
 */
export function RootLayout(): ReactNode {
  // One client per mounted app, created lazily so tests and remounts never
  // share cache across instances.
  const [queryClient] = useState(createQueryClient);

  return (
    <QueryClientProvider client={queryClient}>
      <div className="mx-auto flex min-h-dvh max-w-6xl flex-col gap-6 p-6">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
          <div>
            <p className="text-lg font-semibold">Telco Revenue Assurance Agent</p>
            <p className="text-sm text-muted-foreground">
              Churn, fraud, and quality-of-experience insights for the analyst
            </p>
          </div>
          <nav aria-label="Primary" className="flex gap-2">
            <Link
              to="/"
              activeProps={{ 'aria-current': 'page' }}
              className="rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground hover:bg-background hover:text-foreground"
            >
              Dashboard
            </Link>
            <Link
              to="/chat"
              activeProps={{ 'aria-current': 'page' }}
              className="rounded-md px-3 py-1.5 text-sm font-medium text-muted-foreground hover:bg-background hover:text-foreground"
            >
              Chat
            </Link>
          </nav>
        </header>
        <main className="flex flex-1 flex-col">
          <Outlet />
        </main>
      </div>
    </QueryClientProvider>
  );
}
