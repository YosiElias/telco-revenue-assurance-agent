/**
 * Shared fetch helper for the frozen api-http contract (contracts/openapi.yaml).
 *
 * The browser calls relative `/api` paths only — same-origin through the nginx
 * reverse proxy (or the identical Vite dev proxy) — so there is no API base URL
 * anywhere in the client and CORS never arises. Route strings are pinned to the
 * generated contract types so a typo or a contract change fails to compile.
 *
 * One boundary sits outside the contract: a 401/403 can only come from the
 * platform oauth-proxy in front of /api (the contract declares no such
 * statuses), and apiFetch answers it by starting the browser's login round
 * trip (login-redirect.ts) before mapping the failure to ApiError.
 */

import type { components, paths } from './types';
import { clearLoginRedirect, initiateLoginRedirect } from '@/api/login-redirect';
import { errorSchema } from '@/schemas/error';

/** Every route the contract freezes, as literal types from the generated contract. */
const HEALTH_ROUTE = '/api/v1/health' satisfies keyof paths;
const METRICS_SUMMARY_ROUTE = '/api/v1/metrics/summary' satisfies keyof paths;
const SCORING_RUNS_ROUTE = '/api/v1/scoring/runs' satisfies keyof paths;
const SCORING_RUN_ROUTE = '/api/v1/scoring/runs/{run_id}' satisfies keyof paths;
const CHAT_SESSIONS_ROUTE = '/api/v1/chat/sessions' satisfies keyof paths;
const CHAT_SESSION_ROUTE = '/api/v1/chat/sessions/{session_id}' satisfies keyof paths;
const CHAT_MESSAGES_ROUTE = '/api/v1/chat/sessions/{session_id}/messages' satisfies keyof paths;

/**
 * Route constants shared by the service layer and the test HTTP mocks, so both
 * sides derive from the same contract-frozen strings.
 */
export const apiRoutes = {
  health: HEALTH_ROUTE,
  metricsSummary: METRICS_SUMMARY_ROUTE,
  scoringRuns: SCORING_RUNS_ROUTE,
  scoringRun: (runId: string) => fillPathParam(SCORING_RUN_ROUTE, 'run_id', runId),
  chatSessions: CHAT_SESSIONS_ROUTE,
  chatSession: (sessionId: string) => fillPathParam(CHAT_SESSION_ROUTE, 'session_id', sessionId),
  chatMessages: (sessionId: string) => fillPathParam(CHAT_MESSAGES_ROUTE, 'session_id', sessionId),
} as const;

/** The raw `{param}` templates, for consumers (tests) that substitute their own markers. */
export const apiRouteTemplates = {
  scoringRun: SCORING_RUN_ROUTE,
  chatSession: CHAT_SESSION_ROUTE,
  chatMessages: CHAT_MESSAGES_ROUTE,
} as const;

function fillPathParam(template: string, param: string, value: string): string {
  return template.replace(`{${param}}`, encodeURIComponent(value));
}

type ErrorDetail = components['schemas']['ErrorDetail'];
type ApiErrorCode = components['schemas']['Error']['code'] | 'HTTP_ERROR';

/**
 * Client budget for one request. The contract's worst case is the synchronous
 * chat turn (server-side turn deadline 280s inside the UI nginx 300s proxy
 * timeout), so the browser abort may fire no earlier than 300s.
 */
export const REQUEST_TIMEOUT_MS = 300_000;

/** A failing API response, normalized from the contract's error envelope. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: ApiErrorCode;
  readonly details: readonly ErrorDetail[] | null;

  constructor(status: number, code: ApiErrorCode, message: string, details: ErrorDetail[] | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }

  /**
   * 503 UPSTREAM_UNAVAILABLE is the one retryable failure the contract
   * declares; everything else (4xx, 500) is terminal for the attempt.
   */
  get retryable(): boolean {
    return this.status === 503;
  }
}

async function toApiError(response: Response): Promise<ApiError> {
  let code: ApiErrorCode = response.status === 503 ? 'UPSTREAM_UNAVAILABLE' : 'HTTP_ERROR';
  let message = `Request failed with status ${response.status}`;
  let details: ErrorDetail[] | null = null;
  try {
    const body: unknown = await response.json();
    const parsed = errorSchema.safeParse(body);
    if (parsed.success) {
      code = parsed.data.code;
      message = parsed.data.message;
      details = parsed.data.details;
    }
  } catch {
    // A non-JSON body (an HTML error page from a proxy, a truncated response)
    // keeps the generic fallback above.
  }
  return new ApiError(response.status, code, message, details);
}

/** Anything with zod's parse: response schemas from src/schemas. */
interface ResponseParser<T> {
  parse(data: unknown): T;
}

/**
 * Fetch one API route on a relative path, enforce the client timeout, map
 * failures to ApiError, and validate the response body against its schema.
 */
export async function apiFetch<T>(
  path: string,
  schema: ResponseParser<T>,
  init?: RequestInit,
): Promise<T> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    let response: Response;
    try {
      response = await fetch(path, { ...init, signal: controller.signal });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        throw new Error(
          `Request to ${path} aborted after ${REQUEST_TIMEOUT_MS / 1000}s (no response within the client budget)`,
        );
      }
      throw error;
    }
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        // A 401/403 means the browser has no login session: the proxy
        // answers a sessionless fetch() with its HTML sign-in page, never a
        // 302 the fetch could follow, so only a full-page navigation can
        // start the OAuth round trip. Still throw afterwards — the promise
        // must settle, and when the loop guard suppresses a second redirect
        // the query's error banner is the correct UX.
        initiateLoginRedirect();
      } else {
        // Any other failure passed the proxy, so a session exists: re-arm
        // the redirect for a future expiry.
        clearLoginRedirect();
      }
      throw await toApiError(response);
    }
    // A 2xx response also passed the proxy — re-arm here too, before the
    // body parsing, so even a contract-violating body cannot leave the
    // guard set.
    clearLoginRedirect();
    const body: unknown = await response.json();
    return schema.parse(body);
  } finally {
    clearTimeout(timeoutId);
  }
}
