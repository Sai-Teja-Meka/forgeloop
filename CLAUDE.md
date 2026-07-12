# CLAUDE.md — Forgeloop house rules

## What this repo is
Forgeloop: a multi-tenant SaaS RAG platform whose per-workspace harness
(retrieval parameters, prompt blocks, routing rules — stored as data in
harness.yaml) improves itself via a trace-mining → proposal → validation
loop. The evaluator and promotion gate live in a sealed kernel that the
self-improvement loop can never modify.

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
- Prompt 4 directives:
  - Publish inert-knob metadata NEXT TO the harness JSON Schema as a
    machine-readable sidecar — a list of inert keys with their conditions
    (`query.rewrite_enabled`, `retrieval.rerank_enabled`,
    `retrieval.hybrid_alpha` globally inert in v1; `generation.temperature`
    inert when `provider == anthropic`) — so the Prompt 7 proposer consumes
    it programmatically instead of relying on the code comments above.
  - The JSON Schema has a single source of truth: derive it from the kernel
    `Harness` type (`model_json_schema()`, then tighten — additionalProperties
    false, numeric bounds, string length caps), commit the derived file, and
    pin a test asserting regeneration matches the committed file
    byte-for-byte. Schema drift must fail CI, not be discovered by the
    Prompt 7 proposer.
  - Migration 0004 must BACKFILL harness v1 for existing workspaces from each
    workspace's mode template (dev-DB workspaces predate harnesses), not only
    seed new workspaces at creation time.

## Definition of done, for every task
- All acceptance criteria in the task prompt demonstrably met
- `make verify` green locally (paste the tail of its output)
- No TODO comments without an explanation next to them
- README/docs updated if behavior or setup changed
