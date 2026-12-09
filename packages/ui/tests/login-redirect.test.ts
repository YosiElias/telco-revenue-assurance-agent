import { http, HttpResponse } from 'msw';

import { apiRoutes } from '@/api/client';
import {
  LOGIN_REDIRECT_REARM_MS,
  LOGIN_START_PATH,
  buildLoginRedirectUrl,
  clearLoginRedirect,
  initiateLoginRedirect,
  shouldRedirectToLogin,
} from '@/api/login-redirect';
import { server } from '@/test/setup';

/**
 * The login round trip behind the SPA's OAuth boundary: the pure helpers,
 * the sessionStorage loop guard, and apiFetch's wiring (401/403 start the
 * round trip; every other outcome re-arms it).
 *
 * client.ts consumes the two side-effecting exports, so the module mock
 * wraps them in spies that DELEGATE to the real implementations by default:
 * the helper tests run the real logic, while the apiFetch wiring tests
 * override the behavior for one call (jsdom's navigation is a logging no-op,
 * so the wiring must not depend on it) and assert the call itself.
 */
vi.mock('@/api/login-redirect', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/login-redirect')>();
  return {
    ...actual,
    initiateLoginRedirect: vi.fn(actual.initiateLoginRedirect),
    clearLoginRedirect: vi.fn(actual.clearLoginRedirect),
  };
});

const initiateLoginRedirectMock = vi.mocked(initiateLoginRedirect);
const clearLoginRedirectMock = vi.mocked(clearLoginRedirect);

/** Capture a rejection as a value so the assertions can inspect it. */
function captureRejection(promise: Promise<unknown>): Promise<unknown> {
  return promise.then(
    (value) => {
      throw new Error(`expected a rejection, resolved with ${JSON.stringify(value)}`);
    },
    (error: unknown) => error,
  );
}

/**
 * Fetch the metrics summary through a service instance re-imported with the
 * module mock applied. The vitest setup file imports @/api/client (through
 * the MSW handlers) before any test file's vi.mock registration runs, so
 * the statically imported client holds the real login-redirect binding;
 * resetting the module registry and importing dynamically re-evaluates
 * client.ts against the mock.
 */
async function fetchMetricsSummaryMocked(): Promise<unknown> {
  vi.resetModules();
  const { fetchMetricsSummary } = await import('@/services/metrics');
  return fetchMetricsSummary();
}

afterEach(() => {
  // The real (delegated-to) implementations persist the guard; a stale
  // timestamp would suppress the next test's redirect.
  sessionStorage.clear();
  initiateLoginRedirectMock.mockClear();
  clearLoginRedirectMock.mockClear();
});

test('buildLoginRedirectUrl carries the return path on the login start URL', () => {
  expect(buildLoginRedirectUrl('/chat')).toBe('/api/oauth/start?rd=%2Fchat');
  // The search string is part of the return location and survives encoding.
  expect(buildLoginRedirectUrl('/chat?tab=logs&x=1')).toBe(
    '/api/oauth/start?rd=%2Fchat%3Ftab%3Dlogs%26x%3D1',
  );
});

test('LOGIN_START_PATH is a same-origin relative /api path, not a contract route', () => {
  // Mirrors the contract test's invariant for apiRoutes: the login start
  // endpoint is platform-owned (outside contracts/openapi.yaml) but must
  // still resolve same-origin through the /api proxy.
  expect(LOGIN_START_PATH.startsWith('/api/')).toBe(true);
  expect(new URL(LOGIN_START_PATH, 'https://ui.example.com').pathname).toBe(LOGIN_START_PATH);
});

test('shouldRedirectToLogin: never-set arms, a fresh guard suppresses, 60s re-arms', () => {
  const now = Date.now();
  expect(shouldRedirectToLogin(null, now)).toBe(true);
  expect(shouldRedirectToLogin(now - 10_000, now)).toBe(false);
  // Exactly at the window edge re-arms; 1ms inside it stays suppressed.
  expect(shouldRedirectToLogin(now - LOGIN_REDIRECT_REARM_MS, now)).toBe(true);
  expect(shouldRedirectToLogin(now - LOGIN_REDIRECT_REARM_MS + 1, now)).toBe(false);
});

test('initiateLoginRedirect navigates once and suppresses concurrent repeats', () => {
  const navigate = vi.fn();
  expect(initiateLoginRedirect(navigate)).toBe(true);
  // The jsdom location is http://localhost:3000/ — rd is the bare '/'.
  expect(navigate).toHaveBeenCalledTimes(1);
  expect(navigate).toHaveBeenCalledWith('/api/oauth/start?rd=%2F');

  // A second immediate call (a concurrent 403 from another query on page
  // load) must not navigate again — the guard was set synchronously first.
  const repeat = vi.fn();
  expect(initiateLoginRedirect(repeat)).toBe(false);
  expect(repeat).not.toHaveBeenCalled();

  // clearLoginRedirect re-arms: a non-auth response proved a session.
  clearLoginRedirect();
  const again = vi.fn();
  expect(initiateLoginRedirect(again)).toBe(true);
  expect(again).toHaveBeenCalledWith('/api/oauth/start?rd=%2F');
});

test('the guard re-arms after the 60s window, so a failed round trip cannot wedge the tab', () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date('2026-12-09T12:00:00Z'));
    const first = vi.fn();
    expect(initiateLoginRedirect(first)).toBe(true);

    const suppressed = vi.fn();
    expect(initiateLoginRedirect(suppressed)).toBe(false);
    expect(suppressed).not.toHaveBeenCalled();

    // A minute later (fake time), a reload retries the round trip.
    vi.setSystemTime(new Date('2026-12-09T12:01:00Z'));
    const retried = vi.fn();
    expect(initiateLoginRedirect(retried)).toBe(true);
    expect(retried).toHaveBeenCalledWith('/api/oauth/start?rd=%2F');
  } finally {
    vi.useRealTimers();
  }
});

test('apiFetch starts the login round trip on a live-shaped 403 HTML sign-in page', async () => {
  server.use(
    http.get(apiRoutes.metricsSummary, () =>
      // The oauth-proxy's live answer: an HTML page the fetch can neither
      // render nor follow — not the contract's JSON error envelope.
      HttpResponse.text('<html><body><a href="/api/oauth/start">Log In</a></body></html>', {
        status: 403,
        headers: { 'content-type': 'text/html' },
      }),
    ),
  );
  initiateLoginRedirectMock.mockImplementationOnce(() => true);

  const failure = await captureRejection(fetchMetricsSummaryMocked());
  expect(failure).toHaveProperty('name', 'ApiError');
  expect(failure).toHaveProperty('status', 403);
  // The non-JSON body keeps toApiError's generic fallback message — exactly
  // the toast text the unauthenticated browser showed.
  expect(failure).toHaveProperty('message', 'Request failed with status 403');
  expect(initiateLoginRedirectMock).toHaveBeenCalledTimes(1);
});

test('apiFetch starts the login round trip on a 401 as well', async () => {
  server.use(
    http.get(apiRoutes.metricsSummary, () => HttpResponse.text('Unauthorized', { status: 401 })),
  );
  initiateLoginRedirectMock.mockImplementationOnce(() => true);

  const failure = await captureRejection(fetchMetricsSummaryMocked());
  expect(failure).toHaveProperty('name', 'ApiError');
  expect(failure).toHaveProperty('status', 401);
  expect(initiateLoginRedirectMock).toHaveBeenCalledTimes(1);
});

test('apiFetch never redirects on 200, 400 or 503 — it re-arms the guard instead', async () => {
  // 200 (the default contract handler): resolves, and the re-arm runs.
  await expect(fetchMetricsSummaryMocked()).resolves.toBeTypeOf('object');
  expect(initiateLoginRedirectMock).not.toHaveBeenCalled();
  expect(clearLoginRedirectMock).toHaveBeenCalledTimes(1);

  // 503 (the contract's one retryable) and 400 (validation) both prove the
  // request passed the proxy: mapped errors, never a redirect.
  const nonAuthFailures = [
    [503, { code: 'UPSTREAM_UNAVAILABLE', message: 'Database unavailable', details: null }],
    [400, { code: 'VALIDATION_ERROR', message: 'Request validation failed', details: null }],
  ] as const;
  for (const [status, envelope] of nonAuthFailures) {
    initiateLoginRedirectMock.mockClear();
    clearLoginRedirectMock.mockClear();
    server.use(http.get(apiRoutes.metricsSummary, () => HttpResponse.json(envelope, { status })));
    const failure = await captureRejection(fetchMetricsSummaryMocked());
    expect(failure).toHaveProperty('name', 'ApiError');
    expect(failure).toHaveProperty('status', status);
    expect(initiateLoginRedirectMock).not.toHaveBeenCalled();
    expect(clearLoginRedirectMock).toHaveBeenCalledTimes(1);
  }
});
