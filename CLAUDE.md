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

## Definition of done, for every task
- All acceptance criteria in the task prompt demonstrably met
- `make verify` green locally (paste the tail of its output)
- No TODO comments without an explanation next to them
- README/docs updated if behavior or setup changed
