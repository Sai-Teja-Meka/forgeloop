import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const WORKER_PID_FILE = path.join(__dirname, ".worker.pid");

/** Kill the arq worker spawned in global-setup, whole process tree. */
export default function globalTeardown(): void {
  if (!fs.existsSync(WORKER_PID_FILE)) return;
  const pid = Number(fs.readFileSync(WORKER_PID_FILE, "utf-8").trim());
  try {
    if (process.platform === "win32") {
      // taskkill /t tears down the uv -> python child tree, not just uv.
      execFileSync("taskkill", ["/pid", String(pid), "/t", "/f"], { stdio: "ignore" });
    } else {
      process.kill(-pid, "SIGTERM"); // negative pid = the detached group
    }
  } catch {
    // Already gone — fine.
  } finally {
    fs.rmSync(WORKER_PID_FILE, { force: true });
  }
}
