import '@testing-library/jest-dom/vitest';

import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll } from 'vitest';

import { apiStore, handlers } from './handlers';

/**
 * Vitest setup: jest-dom matchers, the MSW node server with the default
 * contract handlers, and the jsdom polyfills Recharts needs. jsdom ships no
 * ResizeObserver, so ResponsiveContainer gets a no-op stub — the region
 * values stay assertable through the chart's table view.
 */

class ResizeObserverStub implements ResizeObserver {
  observe(): void {
    // no-op: chart sizing is not under test
  }

  unobserve(): void {
    // no-op
  }

  disconnect(): void {
    // no-op
  }
}

if (!('ResizeObserver' in globalThis)) {
  globalThis.ResizeObserver = ResizeObserverStub;
}

export const server = setupServer(...handlers);

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));

afterEach(() => {
  server.resetHandlers();
  apiStore.reset();
});

afterAll(() => server.close());
