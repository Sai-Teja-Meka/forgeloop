# Performance — the truth, not the fix

Baseline load smoke of `POST /workspaces/{id}/query`. The rule for this file:
**measure, do not optimize.** Nothing here has been tuned; it records where
the query path stands today so future work has a starting line.

## Harness

- Canonical: `infra/k6/query_smoke.js` — 50 VUs, constant, 30s, against a
  seeded **Team** org so plan rate caps never dominate the latency picture.
- Fallback (used for the numbers below): `apps/api/scripts/perf_smoke.py`, a
  dependency-free httpx driver with the same intent. k6 is a standalone binary
  that could not be installed in this build environment (locked-down TLS); the
  k6 script is committed and is the intended CI harness.
- Provider: **`canned`** — the deterministic in-process provider. This is
  deliberate: it removes LLM/network latency so the numbers isolate *our*
  pipeline (embed → pgvector retrieve → build_prompt → cite → trace enqueue),
  not a third party's model. Production latency behind a real provider is
  dominated by the LLM call and will be larger.
- Environment: single local node, one `uvicorn` process (no `--workers`),
  dockerized Postgres+pgvector and Redis, worker running for trace writes.

## Numbers (300 requests, concurrency 50, canned provider)

| metric | value |
|---|---|
| throughput | **7.0 req/s** |
| p50 | **5,369 ms** |
| p95 | **13,762 ms** |
| p99 | **18,958 ms** |
| min | 495 ms |
| max | 27,650 ms |
| errors | 0 / 300 |

## The bottleneck: in-process embedding, CPU-bound

A single unloaded query is ~**0.5 s** (min), but p50 climbs to ~5 s and p95 to
~14 s under 50-way concurrency with **zero errors** — the shape of a resource
that *serializes*, not one that *fails*. That resource is the query-time
embedding: `FastembedEmbedder` runs the BAAI/bge-small ONNX model for the
query vector on every call. It is dispatched to a thread
(`anyio.to_thread.run_sync`), but it is CPU-bound, so on a single node 50
concurrent queries contend for a handful of cores and queue behind each other.
The LLM is instant here (canned), and pgvector retrieval over the tiny dev
corpus is negligible, so embedding is unambiguously the dominant cost.

Corroborating evidence: throughput plateaus near 7 req/s regardless of the 50
open connections — the classic signature of a CPU-bound stage behind a limited
worker pool, not I/O wait.

## Candidate optimizations (NOT done — recorded for later)

Truth first; these are hypotheses for a future, separately-measured pass:

1. **Run API with multiple workers / processes** — the single uvicorn process
   is the obvious first lever; embedding parallelizes across cores.
2. **A dedicated embedding service or batch endpoint** — amortize model
   invocation; keep it off the request path.
3. **Cache query embeddings** for repeated/similar questions.
4. **A managed embedding provider** — trade the CPU cost for network latency,
   which parallelizes cleanly.

None of these are implemented. When one is, re-run the harness and add a row —
do not delete this baseline.

## Horizons (post-v1)

The query-path embedding is CPU-bound and **contends at concurrency** — that
is the one thing this baseline proves, and it is the first scaling wall a real
deployment will hit. The first two remedies, explicitly deferred to post-v1:

1. **Query-embedding cache** — identical/near-identical questions re-run the
   ONNX model today; a cache on the query vector removes the hot path's
   dominant cost for repeat traffic.
2. **Dedicated embed capacity** — move embedding off the request process
   (a batch endpoint or a separate embed service/pool), so query latency stops
   competing with every other query for the same handful of cores.

Both are scaling work, not correctness work; neither changes an answer. They
wait until v1 is in real hands and the baseline above is re-measured under
production traffic.
