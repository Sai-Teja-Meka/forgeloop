import path from "node:path";

import { defineConfig } from "@playwright/test";

/**
 * E2E over the REAL stack: dockerized postgres/redis must already be up and
 * migrated (`make e2e` / `make tribulation` do this). Playwright boots the
 * API (dev auth bypass) and the Next dev server; global-setup seeds the demo
 * workspace AND spawns the arq worker, so the golden-journey spec exercises
 * ingest and the loop for real. The `canned` provider makes the LLM/judge
 * deterministic; a shared absolute blob dir lets API and worker see the same
 * uploaded bytes.
 */
export const E2E_ENV: Record<string, string> = {
  FORGELOOP_LLM_PROVIDER: "canned",
  FORGELOOP_JUDGE_PROVIDER: "canned",
  FORGELOOP_BLOB_DIR: path.resolve(__dirname, ".e2e-blobs"),
};

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  // The Next dev server compiles each route on first request; under the
  // worker + arena load these first renders can exceed the 5s default, so
  // give UI assertions real headroom (this is dev-compile latency, not the
  // product being slow).
  expect: { timeout: 20_000 },
  retries: 0,
  globalSetup: "./e2e/global-setup.ts",
  globalTeardown: "./e2e/global-teardown.ts",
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
      env: { FORGELOOP_DEV_AUTH_BYPASS: "1", ...E2E_ENV },
    },
    {
      // Production build + start, NOT `next dev`: dev compiles each route on
      // first request, and under the worker+arena load those first renders
      // flake against any fixed timeout. A built app renders deterministically.
      // NEXT_PUBLIC_API_URL is inlined at build time, so it must be set here.
      command: "pnpm build && pnpm start",
      url: "http://localhost:3000",
      reuseExistingServer: false,
      timeout: 240_000,
      env: { NEXT_PUBLIC_API_URL: "http://localhost:8000" },
    },
  ],
});
