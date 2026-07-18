import path from "node:path";

import { defineConfig } from "@playwright/test";

/**
 * E2E over the real stack: dockerized postgres/redis must already be up and
 * migrated (`make e2e` does this). Playwright boots the API (dev auth
 * bypass) and the Next dev server; global-setup seeds the demo workspace
 * directly in the database — no worker or LLM is involved.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: 0,
  globalSetup: "./e2e/global-setup.ts",
  use: {
    baseURL: "http://localhost:3000",
  },
  webServer: [
    {
      command: "uv run uvicorn app.main:app --port 8000",
      cwd: path.resolve(__dirname, "../api"),
      url: "http://localhost:8000/healthz",
      // Never reuse: a lingering server from an older checkout silently
      // tests stale code (it happened - a pre-billing API 404'd /billing).
      // If the port is busy, Playwright fails loudly; stop `make dev` first.
      reuseExistingServer: false,
      timeout: 60_000,
      env: { FORGELOOP_DEV_AUTH_BYPASS: "1" },
    },
    {
      command: "pnpm dev",
      url: "http://localhost:3000",
      // Never reuse: a lingering server from an older checkout silently
      // tests stale code (it happened - a pre-billing API 404'd /billing).
      // If the port is busy, Playwright fails loudly; stop `make dev` first.
      reuseExistingServer: false,
      timeout: 120_000,
      env: { NEXT_PUBLIC_API_URL: "http://localhost:8000" },
    },
  ],
});
