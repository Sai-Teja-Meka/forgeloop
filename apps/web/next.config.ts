import path from "node:path";

import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  transpilePackages: ["@forgeloop/schemas"],
  // Self-contained server bundle for the production Docker image, gated behind
  // NEXT_STANDALONE (set in infra/docker/web.Dockerfile). It stays OFF for
  // local `make verify` because standalone's node_modules tracing needs
  // symlinks, which unprivileged Windows forbids (EPERM) — that would turn a
  // Windows dev box's verify red. Linux (Docker + CI) has no such limit.
  output: process.env.NEXT_STANDALONE ? "standalone" : undefined,
  // Standalone tracing needs the monorepo root (two levels up) to collect the
  // pnpm-linked workspace deps. Only consulted when standalone is on.
  outputFileTracingRoot: path.join(__dirname, "../.."),
  // `make verify` sets NEXT_DIST_DIR=.next-verify so its production build
  // never shares .next with a running dev server (concurrent writers corrupt
  // the cache). Dev and plain builds keep the default.
  distDir: process.env.NEXT_DIST_DIR ?? ".next",
};

export default nextConfig;
