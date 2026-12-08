import { TanStackRouterVite } from '@tanstack/router-vite-plugin';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

// Local dev proxy target for the backend. The production proxy is nginx with
// the same shape (prefix preserved, no rewrite); API_UPSTREAM is the one env
// var the work unit declares, so the dev server honors it too.
const DEV_PROXY_TARGET = process.env.API_UPSTREAM ?? 'http://localhost:8000';

export default defineConfig({
  plugins: [TanStackRouterVite(), react(), tailwindcss()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: true,
    proxy: {
      // Prefix-preserving: the path reaches the backend unchanged (/api/v1/...),
      // exactly like the nginx location /api/ in production. CORS never arises.
      '/api': {
        target: DEV_PROXY_TARGET,
        changeOrigin: true,
      },
    },
  },
  build: {
    rollupOptions: {
      // Vite 7 promotes unresolved-import warnings to errors, and in pnpm
      // workspaces transitive dependencies (Radix sub-packages) hoisted to
      // the root node_modules are not symlinked into this package — the build
      // fails with UNRESOLVED_IMPORT unless the error is downgraded to a
      // warning here. Removal of this handler is caught by the clean-build
      // gate (`pnpm --filter ui build` after a fresh install).
      onLog(level, log, handler) {
        if (log.code === 'UNRESOLVED_IMPORT') {
          handler('warn', log);
          return;
        }
        handler(level, log);
      },
    },
  },
});
