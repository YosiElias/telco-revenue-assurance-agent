/**
 * The browser's login round trip to the platform OAuth boundary.
 *
 * The deployment places the oauth-proxy sidecar in front of the API (the UI
 * nginx /api/ proxy forwards to it), so the SPA shell at / is served
 * unauthenticated while a sessionless /api call gets a 403 carrying the
 * proxy's HTML sign-in page — a response a fetch() can neither render nor
 * follow into the cluster OAuth consent. The only way into a session is a
 * full-page navigation to the proxy's login start endpoint, which walks the
 * OAuth flow and lands the browser back on the SPA with the session cookie
 * set.
 *
 * LOGIN_START_PATH is platform-owned and deliberately NOT one of the
 * apiRoutes in client.ts: /api/oauth/start is outside the frozen api-http
 * contract (contracts/openapi.yaml declares no such path), so joining it
 * there would fail the contract-pinned `satisfies keyof paths` and the
 * static route-count test.
 */

/** The oauth-proxy login start endpoint, reached through the same-origin /api/ proxy. */
export const LOGIN_START_PATH = '/api/oauth/start';

/**
 * sessionStorage key for the epoch-ms timestamp of the last initiated round
 * trip. sessionStorage (not localStorage): the guard must survive the
 * full-page navigation — same tab, same origin — and die with the tab.
 */
const REDIRECT_AT_KEY = 'ui.loginRedirectAt';

/**
 * A failed round trip must not wedge the tab forever: after this window the
 * guard re-arms, so a reload (or the next page load's API calls) retries.
 */
export const LOGIN_REDIRECT_REARM_MS = 60_000;

/**
 * The URL that starts the login round trip and returns to `rd` afterwards.
 *
 * `rd` is always the current same-origin location (pathname + search): the
 * oauth-proxy only accepts redirect targets starting with a single `/` —
 * absolute URLs are sanitized server-side to `/` — so passing the pathname
 * is open-redirect safe by construction.
 */
export function buildLoginRedirectUrl(rd: string): string {
  return `${LOGIN_START_PATH}?rd=${encodeURIComponent(rd)}`;
}

/**
 * Whether a redirect may start, given the last redirect's timestamp: never
 * having redirected arms it, and a timestamp at least one re-arm window old
 * arms it again (a round trip that long ago has failed or completed).
 */
export function shouldRedirectToLogin(lastRedirectAt: number | null, now: number): boolean {
  return lastRedirectAt === null || now - lastRedirectAt >= LOGIN_REDIRECT_REARM_MS;
}

/**
 * The guard timestamp, or null when never set (or not a finite number — a
 * corrupted value must read as unguarded, never as a permanent suppress).
 * Storage errors propagate to the caller's handling.
 */
function readLastRedirectAt(): number | null {
  const raw = sessionStorage.getItem(REDIRECT_AT_KEY);
  if (raw === null) {
    return null;
  }
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Navigate the browser to the login round trip — at most once per arm.
 *
 * The sessionStorage guard is checked and written synchronously before
 * navigating, so concurrent 401/403 responses on page load (metrics,
 * sessions, chat) navigate exactly once; the guard survives the navigation
 * and is cleared by clearLoginRedirect() on any response that is not
 * 401/403 — such a response passed the proxy, proving a session exists.
 * A storage failure (disabled, quota, private mode) must never break the
 * API call path: it falls through unguarded, so the redirect still happens.
 *
 * `navigate` is injectable for the tests only: jsdom cannot spy
 * window.location.assign (a non-configurable accessor whose navigation is
 * a no-op there). Returns whether this call navigated.
 */
export function initiateLoginRedirect(
  navigate: (url: string) => void = (url) => window.location.assign(url),
): boolean {
  const now = Date.now();
  try {
    if (!shouldRedirectToLogin(readLastRedirectAt(), now)) {
      return false;
    }
    sessionStorage.setItem(REDIRECT_AT_KEY, String(now));
  } catch {
    // Storage unavailable or unwritable: proceed unguarded — still redirect.
  }
  navigate(buildLoginRedirectUrl(window.location.pathname + window.location.search));
  return true;
}

/**
 * Re-arm the guard. Called on every API outcome that is not 401/403 (see
 * apiFetch), so a future session expiry can redirect again. Storage
 * failures are swallowed for the same reason as in initiateLoginRedirect.
 */
export function clearLoginRedirect(): void {
  try {
    sessionStorage.removeItem(REDIRECT_AT_KEY);
  } catch {
    // Swallowed: housekeeping must never break the API call path.
  }
}
