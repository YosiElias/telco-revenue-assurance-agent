import { createRootRoute } from '@tanstack/react-router';

import { RootLayout } from '@/components/root-layout';

/** Route root: mounts the app layout (QueryClientProvider + nav + Outlet). */
export const Route = createRootRoute({
  component: RootLayout,
});
