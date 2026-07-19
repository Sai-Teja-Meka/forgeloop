# CLAUDE.md — Forgeloop house rules

## What this repo is
Forgeloop: a multi-tenant SaaS RAG platform whose per-workspace harness
(retrieval parameters, prompt blocks, routing rules — stored as data in
harness.yaml) improves itself via a trace-mining → proposal → validation
loop. The evaluator and promotion gate live in a sealed kernel that the
self-improvement loop can never modify.

## Product intent
The `/traces/ingest` API is the platform WEDGE, not an archive: it exists so
customers point the loop at ANY agent's execution traces, not just our own
pipeline's — Forgeloop sells self-improvement over a foreign agent's traffic.
This shapes hard rules elsewhere: external traces are MINABLE (weakness fuel
via feedback) but never REPLAYABLE (a foreign prompt can't clear the arena's
replay-fidelity check), so an ingest-only arena runs on the customer's GOLDEN
SET alone — which makes canonization the wedge customer's steering wheel:
what they canonize is what the loop is measured against and dares not
regress. The v1 proposer is HEURISTIC by design (kind + counts, never the
trace text); an LLM-backed proposer is a sanctioned post-v1 upgrade, and when
it lands it MUST take its untrusted inputs through the same `fence_untrusted`
path build_prompt and the miner already use — the injection invariant is not
re-earned per component, it is inherited.

## Stack (do not substitute without being asked)
- Monorepo: pnpm workspaces + Turborepo
- apps/web: Next.js 15 (App Router), TypeScript strict, Tailwind, shadcn/ui
- apps/api: FastAPI, Python 3.12, uv, SQLAlchemy 2.0 + Alembic, Pydantic v2
- apps/worker: arq on Redis
- Data: Postgres 16 + pgvector (vectors live in Postgres; no separate
  vector DB), Redis for queues/rate limits
- Embeddings: fastembed (BAAI/bge-small-en-v1.5)
- LLMs: provider factory — anthropic | groq | gemini | ollama, selected
  per workspace; default ollama in dev so everything runs free and local
- Tests: pytest + pytest-asyncio, vitest, Playwright
- Lint/type: ruff; mypy --strict on kernel/; eslint + tsc --noEmit

## Non-negotiables
1. `make verify` must be green before you may declare any task done.
   It runs: lint, typecheck, unit tests, integration tests (against
   dockerized postgres+redis), and both app builds.
2. kernel/ is sacred. Pure single-purpose functions; I/O only through
   injected ports; mypy --strict; >=95% branch coverage; property-based
   tests where sensible. Code under selfharness/ may call kernel
   interfaces but must never write to files under kernel/ or alter
   evaluator rubric files. CI enforces this seal.
3. Every API route: authenticated, tenancy-scoped (org_id constrained in
   every query), Pydantic-validated request AND response. No raw dicts
   across module boundaries.
4. Schema changes only through Alembic migrations. Never edit a merged
   migration.
5. Secrets only via environment; keep .env.example current; never commit
   real credentials.
6. Small commits, conventional-commit messages, one concern per commit.
7. When unsure, write the failing test first and let the test define
   the truth.

## Field notes
- kernel/ import carve-out: `pypdf` and `python-docx` are the ONLY sanctioned
  direct third-party imports inside kernel/ (in kernel/parse.py). They are pure
  bytes->text transforms — no network, no filesystem, no env. This is NOT
  precedent for other libraries in kernel/; everything else (db, embeddings,
  http, yaml, queues) stays behind injected ports.
- Inert harness knobs (v1): `query.rewrite_enabled`, `retrieval.rerank_enabled`,
  and `retrieval.hybrid_alpha` have no real implementation yet —
  rewrite_enabled's "on" branch is only whitespace normalization; the other two
  are stored but unused. The future self-improvement loop must EXCLUDE inert
  keys from proposals until they are implemented, or the validation arena
  wastes runs measuring no-ops. Each site carries a code comment.
- `generation.temperature` is provider-conditionally inert: the anthropic
  adapter omits it entirely (the API rejects sampling params on current Claude
  models), while groq/gemini/ollama send it live. A temperature proposal is a
  no-op for anthropic-backed workspaces.
- Harness schema + inert sidecar (landed in Prompt 4): the kernel `Harness`
  type is the single source of truth. `apps/api/app/harness/harness.schema.json`
  is DERIVED from it (`make harness-schema`; never hand-edit — a test pins the
  committed file to the derivation byte-for-byte, so drift fails CI). The
  machine-readable inert-knob sidecar lives NEXT TO it at
  `apps/api/app/harness/harness.inert.json` (rewrite/rerank/hybrid_alpha
  globally inert in v1; `generation.temperature` inert when
  `provider == anthropic`); the Prompt 7 proposer must consume the sidecar,
  not code comments, and never propose changes to a key while its condition
  holds. Harness version rows are immutable; activation/rollback is only a
  move of `workspaces.active_harness_version`.
- Trace rows are EPHEMERAL by policy (env-configurable retention TTL, daily
  sweep — landed in Prompt 5). Any long-lived object must SNAPSHOT what it
  needs from a trace, never reference it: golden items copy question/answer
  content (already the design), and Prompt 7 `weakness_reports` must embed
  exemplar query text/summaries alongside `exemplar_trace_ids` — a report
  that stores only trace ids dangles after the retention sweep. Treat trace
  ids in long-lived rows as breadcrumbs for debugging, never as data
  dependencies.
- The TWO-STEP PUSH is the sanctioned ritual for any work containing kernel
  commits: the `kernel-seal` CI job diffs the WHOLE PUSH RANGE (base...HEAD),
  so one push carrying both `kernel/` and `selfharness/` commits fails even
  when every individual commit is clean. Push the kernel commit(s) first
  (`git push origin <kernel-sha>:master`), then the rest. This range-wide
  diff is deliberate — it forces kernel changes to land and be reviewable in
  isolation — and must NOT be weakened to per-commit checks. Corollary:
  kernel API changes must stay backward compatible for one push, because the
  first push's CI runs the OLD selfharness against the NEW kernel and must be
  green (this is why decide_promotion's harness pair is optional and fails
  safe to queue_for_human).
- Promotion tiers live INSIDE the sealed gate (kernel/gate.py), not the UI or
  the loop: decide_promotion returns promote | queue_for_human | reject, and
  the tier derives from the actual Harness diff computed in the kernel —
  knob-only changes may land themselves; any `prompt.*` change and any
  `generation.provider`/`generation.model` swap always queues for a human.
  The gate diffs the STORED harness pair, never the post-override effective
  pair, so an env override can't mask a provider/model change.
- External traces (`source='external'`, the /traces/ingest wedge) are
  MINABLE, never REPLAYABLE. The miner clusters them as weakness fuel via
  user feedback — the uncited-answer check stays pipeline-only, because
  citations are our pipeline's contract, not the foreign agent's. The
  arena's shadow-sampler (`loop.exemplar_replays`) excludes them from every
  replay set: an incumbent replay of a foreign prompt can never reproduce
  its stored hash, so selecting one would abort every run by construction.
  Do NOT "fix" an all-external arena by skipping the fidelity check.
- Temporally inert (ingest-time) keys: `chunking.*` applies at INGEST time,
  so a validation arena that replays queries against an already-ingested
  corpus can never observe chunking changes. The sidecar classifies every
  schema leaf key with `applies_at: ingest|query`; the Prompt 7 proposer
  must EXCLUDE `applies_at == "ingest"` keys until the arena supports shadow
  re-ingestion of the corpus under a candidate harness.

## Definition of done, for every task
- All acceptance criteria in the task prompt demonstrably met
- `make verify` green locally (paste the tail of its output)
- No TODO comments without an explanation next to them
- README/docs updated if behavior or setup changed
