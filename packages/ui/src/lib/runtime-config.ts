/**
 * Optional runtime configuration injected by the serving layer.
 *
 * `index.html` loads `/runtime-config.js` (served by nginx from container env)
 * before the module entry. Under `vite dev` that file 404s — there is no nginx —
 * so the reader treats `window.__RUNTIME_CONFIG__` as strictly optional and
 * falls back to `import.meta.env`, then to compiled-in defaults. Nothing here
 * may ever hold an API base URL: the browser calls relative `/api` paths only
 * (same-origin through the nginx reverse proxy), and endpoints are cluster
 * configuration, never browser configuration.
 */

/** Shape of the script nginx renders from the UI Deployment's environment. */
export interface RuntimeConfig {
  /**
   * Client-side bound for the chat input. The server enforces the contract's
   * own limit (8000 characters) regardless of this display hint.
   */
  readonly chatMaxLength: number;
}

interface RuntimeConfigWindow {
  readonly __RUNTIME_CONFIG__?: unknown;
}

const DEFAULT_CHAT_MAX_LENGTH = 8000;

const DEFAULT_RUNTIME_CONFIG: RuntimeConfig = {
  chatMaxLength: DEFAULT_CHAT_MAX_LENGTH,
};

function readChatMaxLength(injected: unknown): number | undefined {
  if (typeof injected !== 'object' || injected === null) {
    return undefined;
  }
  const raw = (injected as { chatMaxLength?: unknown }).chatMaxLength;
  if (typeof raw !== 'number' || !Number.isInteger(raw) || raw < 1) {
    return undefined;
  }
  return raw;
}

/** Build-time env values arrive as loosely-typed strings (vite/client). */
function readBuildTimeChatMaxLength(env: Record<string, unknown>): number | undefined {
  const raw = env.VITE_CHAT_MAX_LENGTH;
  if (typeof raw !== 'string' || raw === '') {
    return undefined;
  }
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 1) {
    return undefined;
  }
  return parsed;
}

/**
 * Read the runtime config, never throwing: a missing, malformed, or partially
 * valid injection falls back per key to build-time env, then to defaults.
 */
export function readRuntimeConfig(): RuntimeConfig {
  const globalWindow = globalThis as typeof globalThis & RuntimeConfigWindow;
  const injected = globalWindow.__RUNTIME_CONFIG__;
  const injectedMaxLength = readChatMaxLength(injected);
  if (injectedMaxLength !== undefined) {
    return { chatMaxLength: injectedMaxLength };
  }
  const buildTimeMaxLength = readBuildTimeChatMaxLength(import.meta.env);
  if (buildTimeMaxLength !== undefined) {
    return { chatMaxLength: buildTimeMaxLength };
  }
  return DEFAULT_RUNTIME_CONFIG;
}
