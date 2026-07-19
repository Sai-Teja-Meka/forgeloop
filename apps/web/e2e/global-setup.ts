import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

import { E2E_ENV } from "../playwright.config";

const WORKER_PID_FILE = path.join(__dirname, ".worker.pid");

/**
 * Seed the demo workspaces straight into the dev database, then spawn the arq
 * worker so the golden-journey spec's uploads and loop runs actually execute.
 * The worker shares the API's canned-provider env and blob dir (E2E_ENV).
 */
export default function globalSetup(): void {
  const apiDir = path.resolve(__dirname, "../../api");
  const workerDir = path.resolve(__dirname, "../../worker");

  const stdout = execFileSync("uv", ["run", "python", "scripts/seed_demo.py"], {
    cwd: apiDir,
    encoding: "utf-8",
    env: { ...process.env, ...E2E_ENV },
  });
  const lastLine = stdout.trim().split("\n").at(-1);
  if (!lastLine) throw new Error("seed_demo.py produced no output");
  JSON.parse(lastLine); // fail loudly here if the seed did not print JSON
  fs.writeFileSync(path.join(__dirname, ".seed.json"), lastLine);

  // Detached so we own the whole process tree for teardown. Its stdout/stderr
  // go to a log file for post-mortem if the journey stalls.
  const log = fs.openSync(path.join(__dirname, ".worker.log"), "w");
  const worker = spawn("uv", ["run", "arq", "worker.main.WorkerSettings"], {
    cwd: workerDir,
    env: { ...process.env, ...E2E_ENV },
    detached: true,
    stdio: ["ignore", log, log],
  });
  if (worker.pid === undefined) throw new Error("failed to spawn arq worker");
  fs.writeFileSync(WORKER_PID_FILE, String(worker.pid));
  worker.unref();

  // Block until the worker has actually connected and started, so the first
  // spec doesn't race a cold worker (uv + fastembed import take a few seconds).
  const logPath = path.join(__dirname, ".worker.log");
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    const contents = fs.existsSync(logPath) ? fs.readFileSync(logPath, "utf-8") : "";
    if (contents.includes("Starting worker for")) return;
    if (worker.exitCode !== null) {
      throw new Error(`arq worker exited early (code ${worker.exitCode}):\n${contents}`);
    }
    execFileSync(process.execPath, ["-e", "setTimeout(()=>{}, 500)"]); // ~0.5s sleep
  }
  throw new Error("arq worker did not report ready within 60s");
}
