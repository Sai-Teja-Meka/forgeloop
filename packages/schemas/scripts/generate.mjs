// Regenerates openapi.json from the FastAPI app, then the typed TS client from it.
// Run via: pnpm --filter @forgeloop/schemas run generate  (or `make schema-gen`)
import { execSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const pkgRoot = path.resolve(scriptsDir, "..");
const apiDir = path.resolve(pkgRoot, "../../apps/api");
const specPath = path.join(pkgRoot, "openapi.json");

execSync(`uv run python scripts/export_openapi.py "${specPath}"`, {
  cwd: apiDir,
  stdio: "inherit",
});
execSync(`pnpm exec openapi-typescript "${specPath}" -o src/schema.d.ts`, {
  cwd: pkgRoot,
  stdio: "inherit",
});
