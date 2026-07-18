import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

/** Seed the demo workspaces straight into the dev database (the script only
 * needs postgres, so ordering against the web servers does not matter) and
 * hand the ids to the tests via a file. */
export default function globalSetup(): void {
  const apiDir = path.resolve(__dirname, "../../api");
  const stdout = execFileSync("uv", ["run", "python", "scripts/seed_demo.py"], {
    cwd: apiDir,
    encoding: "utf-8",
  });
  const lastLine = stdout.trim().split("\n").at(-1);
  if (!lastLine) throw new Error("seed_demo.py produced no output");
  JSON.parse(lastLine); // fail loudly here if the seed did not print JSON
  fs.writeFileSync(path.join(__dirname, ".seed.json"), lastLine);
}
