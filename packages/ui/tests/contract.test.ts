import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { format } from 'prettier';

import { REQUEST_TIMEOUT_MS, apiRouteTemplates, apiRoutes } from '@/api/client';
import { readRuntimeConfig } from '@/lib/runtime-config';

const testsDir = dirname(fileURLToPath(import.meta.url));
const packageRoot = resolve(testsDir, '..');
const repoRoot = resolve(packageRoot, '../..');
const committedTypesPath = join(packageRoot, 'src/api/types.ts');

/**
 * frontend-ac-1 — regenerated types zero-diff. Regenerates
 * src/api/types.ts from contracts/openapi.yaml into scratch space (outside
 * the repo), normalizes it with the shared prettier config — exactly the
 * flow `make check-generated` pins — and requires the committed file to be
 * byte-identical.
 */
test('regenerated API types are zero-diff against contracts/openapi.yaml', async () => {
  const scratchDir = mkdtempSync(join(tmpdir(), 'ui-types-check-'));
  try {
    const generatedPath = join(scratchDir, 'types.ts');
    execFileSync(
      join(packageRoot, 'node_modules/.bin/openapi-typescript'),
      [join(repoRoot, 'contracts/openapi.yaml'), '--output', generatedPath],
      { stdio: 'pipe' },
    );
    const prettierConfig = JSON.parse(
      readFileSync(join(repoRoot, 'packages/configs/.prettierrc.json'), 'utf8'),
    ) as Record<string, unknown>;
    const normalized = await format(readFileSync(generatedPath, 'utf8'), {
      ...prettierConfig,
      filepath: 'types.ts',
    });
    const committed = readFileSync(committedTypesPath, 'utf8');
    expect(normalized).toBe(committed);
  } finally {
    rmSync(scratchDir, { recursive: true, force: true });
  }
}, 60_000);

/**
 * frontend-ac-4 — the API client is pinned to relative /api paths derived
 * from the contract route constants: every static route is a same-origin
 * relative path, the parametrized builders stay under /api, and the client
 * timeout never drops below the backend worst case.
 */
test('API route constants are relative /api paths only', () => {
  const staticRoutes = [
    apiRoutes.health,
    apiRoutes.metricsSummary,
    apiRoutes.scoringRuns,
    apiRoutes.chatSessions,
  ];
  expect(staticRoutes).toHaveLength(4);
  for (const route of staticRoutes) {
    expect(route.startsWith('/api/')).toBe(true);
    // A relative path resolves against any origin and keeps its own pathname;
    // an absolute URL would carry a scheme/host here.
    expect(new URL(route, 'https://ui.example.com').pathname).toBe(route);
  }
});

test('parametrized route builders stay under the /api prefix', () => {
  const runRoute = apiRoutes.scoringRun('0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234');
  expect(runRoute).toBe('/api/v1/scoring/runs/0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234');
  expect(new URL(runRoute, 'https://ui.example.com').pathname).toBe(runRoute);

  const messagesRoute = apiRoutes.chatMessages('7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c');
  expect(messagesRoute).toBe('/api/v1/chat/sessions/7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c/messages');

  // Path values are URL-encoded on the way in.
  expect(apiRoutes.scoringRun('not a uuid')).toBe('/api/v1/scoring/runs/not%20a%20uuid');
});

test('route templates match the frozen contract path shapes', () => {
  expect(apiRouteTemplates.scoringRun).toBe('/api/v1/scoring/runs/{run_id}');
  expect(apiRouteTemplates.chatSession).toBe('/api/v1/chat/sessions/{session_id}');
  expect(apiRouteTemplates.chatMessages).toBe('/api/v1/chat/sessions/{session_id}/messages');
});

test('client abort timeout is at least the backend worst case (300s)', () => {
  expect(REQUEST_TIMEOUT_MS).toBeGreaterThanOrEqual(300_000);
});

/**
 * frontend-ac-6 (config-assertion half; the container smoke test under a
 * non-root UID is Phase 6) — the nginx template keeps port 8080, the SPA
 * fallback, the prefix-preserving /api proxy with 300s timeouts, and no
 * WebSocket upgrade machinery.
 */
test('nginx template keeps the contracted proxy shape', () => {
  const template = readFileSync(join(packageRoot, 'nginx/default.conf.template'), 'utf8');

  expect(template).toMatch(/listen 8080;/);
  expect(template).toMatch(/try_files \$uri \$uri\/ \/index\.html;/);
  expect(template).toMatch(/location \/api\/ \{/);
  // Prefix preserved: the /api/ path is proxied to ${API_UPSTREAM}/api/.
  expect(template).toMatch(/proxy_pass \$\{API_UPSTREAM\}\/api\/;/);
  expect(template).toMatch(/proxy_read_timeout 300s;/);
  expect(template).toMatch(/proxy_send_timeout 300s;/);
  expect(template).toMatch(/proxy_set_header Host \$host;/);
  expect(template).toMatch(/proxy_set_header X-Real-IP \$remote_addr;/);
  expect(template).toMatch(/proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;/);
  expect(template).toMatch(/proxy_set_header X-Forwarded-Proto \$scheme;/);
  // Chat is a synchronous POST — no WebSocket transport anywhere.
  expect(template).not.toMatch(/proxy_set_header\s+Upgrade/i);
  expect(template).not.toMatch(/http_upgrade/);
});

/**
 * KB gotcha — the Vite dev proxy must handle the /api prefix exactly like
 * the nginx production proxy (forwarded unchanged, never rewritten), or
 * every call 404s in one of the two environments.
 */
test('vite dev proxy forwards the /api prefix unchanged', () => {
  const viteConfig = readFileSync(join(packageRoot, 'vite.config.ts'), 'utf8');
  expect(viteConfig).toMatch(/'\/api':\s*\{/);
  // No rewrite key: the path is forwarded exactly as the browser sent it.
  expect(viteConfig).not.toMatch(/rewrite\s*:/);
  expect(viteConfig).toMatch(/API_UPSTREAM/);
});

/**
 * KB gotcha — Vite 7 promotes unresolved-import warnings to errors, and in
 * pnpm workspaces transitive deps (Radix sub-packages) hoisted to the root
 * node_modules are not symlinked into this package. The build only passes
 * because vite.config.ts downgrades UNRESOLVED_IMPORT to a warning; this
 * pins the downgrade so it is not "cleaned up" away.
 */
test('vite build config downgrades UNRESOLVED_IMPORT to a warning', () => {
  const viteConfig = readFileSync(join(packageRoot, 'vite.config.ts'), 'utf8');
  expect(viteConfig).toMatch(/onLog\(level, log, handler\)/);
  expect(viteConfig).toMatch(/UNRESOLVED_IMPORT/);
  expect(viteConfig).toMatch(/handler\('warn', log\)/);
});

/**
 * KB gotcha — routeTree.gen.ts is generated by the router plugin during
 * dev/build, but the build script runs `tsc` first: on a fresh clone the
 * type-check fails before any generator has run unless the generated tree
 * is committed. It is committed and must stay committed, covering both v1
 * surfaces.
 */
test('committed route tree exists and covers both v1 surfaces', () => {
  const routeTree = readFileSync(join(packageRoot, 'src/routeTree.gen.ts'), 'utf8');
  expect(routeTree).toMatch(/'\/'/);
  expect(routeTree).toMatch(/'\/chat'/);
});

/**
 * frontend-ac-5 — the runtime-config reader treats
 * window.__RUNTIME_CONFIG__ as optional: absent (the `vite dev` 404 case),
 * malformed, or partially valid values all fall back without throwing.
 */
test('runtime config falls back to defaults when absent', () => {
  const testWindow = window as typeof window & { __RUNTIME_CONFIG__?: unknown };
  delete testWindow.__RUNTIME_CONFIG__;
  expect(() => readRuntimeConfig()).not.toThrow();
  expect(readRuntimeConfig()).toEqual({ chatMaxLength: 8000 });
});

test('runtime config falls back to defaults when malformed', () => {
  const testWindow = window as typeof window & { __RUNTIME_CONFIG__?: unknown };
  testWindow.__RUNTIME_CONFIG__ = 'not an object';
  expect(readRuntimeConfig()).toEqual({ chatMaxLength: 8000 });

  testWindow.__RUNTIME_CONFIG__ = { chatMaxLength: 'not a number' };
  expect(readRuntimeConfig()).toEqual({ chatMaxLength: 8000 });

  testWindow.__RUNTIME_CONFIG__ = { chatMaxLength: 0 };
  expect(readRuntimeConfig()).toEqual({ chatMaxLength: 8000 });
  delete testWindow.__RUNTIME_CONFIG__;
});

test('runtime config prefers a valid injected value', () => {
  const testWindow = window as typeof window & { __RUNTIME_CONFIG__?: unknown };
  testWindow.__RUNTIME_CONFIG__ = { chatMaxLength: 500 };
  expect(readRuntimeConfig()).toEqual({ chatMaxLength: 500 });
  delete testWindow.__RUNTIME_CONFIG__;
});

test('runtime config falls back to build-time env before defaults', () => {
  vi.stubEnv('VITE_CHAT_MAX_LENGTH', '42');
  try {
    expect(readRuntimeConfig()).toEqual({ chatMaxLength: 42 });
  } finally {
    vi.unstubAllEnvs();
  }
});
