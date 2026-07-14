import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  transpilePackages: ["@forgeloop/schemas"],
  // `make verify` sets NEXT_DIST_DIR=.next-verify so its production build
  // never shares .next with a running dev server (concurrent writers corrupt
  // the cache). Dev and plain builds keep the default.
  distDir: process.env.NEXT_DIST_DIR ?? ".next",
};

export default nextConfig;
