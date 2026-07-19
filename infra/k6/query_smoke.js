// k6 smoke: 50 VUs on POST /query against the dev stack.
//
// Truth, not optimization: this measures where the query path spends time
// under concurrency. Point it at a SEEDED TEAM org (env WORKSPACE_ID + the
// dev-bypass org header) so plan rate caps don't dominate the picture —
// rider 4. The `canned` provider removes LLM nondeterminism so what's left is
// OUR pipeline (embed -> pgvector retrieve -> build_prompt -> cite -> trace).
//
// Run:  make k6-smoke              (seeds, boots nothing — stack must be up)
// or:   WORKSPACE_ID=... ORG_ID=... k6 run infra/k6/query_smoke.js
import http from "k6/http";
import { check } from "k6";
import { Trend } from "k6/metrics";

const API = __ENV.API_URL || "http://localhost:8000";
const WORKSPACE_ID = __ENV.WORKSPACE_ID;
const ORG_ID = __ENV.ORG_ID || "org_perf";

const queryLatency = new Trend("query_latency_ms", true);

export const options = {
  scenarios: {
    smoke: { executor: "constant-vus", vus: 50, duration: "30s" },
  },
  thresholds: {
    // Documented, not enforced as a gate here — perf.md records the truth.
    query_latency_ms: ["p(95)<10000"],
    http_req_failed: ["rate<0.05"],
  },
};

export default function () {
  if (!WORKSPACE_ID) throw new Error("set WORKSPACE_ID to a seeded team workspace");
  const res = http.post(
    `${API}/workspaces/${WORKSPACE_ID}/query`,
    JSON.stringify({ question: "How is the station powered?" }),
    {
      headers: {
        "Content-Type": "application/json",
        "X-Dev-Org-Id": ORG_ID,
        "X-Dev-User-Id": "user_perf",
        "X-Dev-Role": "owner",
      },
    },
  );
  queryLatency.add(res.timings.duration);
  check(res, {
    "status 200": (r) => r.status === 200,
    "has citations": (r) => {
      try {
        return JSON.parse(r.body).citations !== undefined;
      } catch {
        return false;
      }
    },
  });
}
