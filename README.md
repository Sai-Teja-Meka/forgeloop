# Forgeloop

A multi-tenant SaaS RAG platform whose per-workspace **harness** (retrieval
parameters, prompt blocks, routing rules — stored as data in `harness.yaml`)
improves itself via a trace-mining → proposal → validation loop. The evaluator
and promotion gate live in a **sealed kernel** the self-improvement loop can
never modify. A workspace's version only ticks when a validated improvement
lands: no improvement, no time passes.

Every other RAG tool ships static. Forgeloop ships a gradient.

## Prerequisites

- **Docker** (Desktop on Windows/macOS) — dev Postgres + Redis
- **Node 20+** with corepack (`corepack enable pnpm` gives you the pinned pnpm)
- **[uv](https://docs.astral.sh/uv/)** — Python 3.12 toolchain
- **GNU make** — on Windows: `winget install ezwinports.make`

## Quickstart (five minutes)

```sh
git clone <repo> forgeloop && cd forgeloop
corepack enable pnpm   # once per machine
make setup             # pnpm install + uv sync --all-packages
make db-up             # postgres:16 + pgvector and redis:7, waits for healthy
make verify            # lint + typecheck + tests + builds — the done-word
make dev               # web on :3000, api on :8000
```

Open <http://localhost:3000> — the page renders live `/healthz` data through
the generated typed client and should show `db: ok` and `redis: ok`.

## Layout

| Path | What it is |
|---|---|
| `apps/api` | FastAPI + SQLAlchemy 2 + Alembic (Python 3.12, uv workspace member) |
| `apps/api/app/kernel` | The sealed kernel — see its README for the seal rules |
| `apps/api/app/selfharness` | The self-improvement loop — may never write into `kernel/` |
| `apps/worker` | arq worker on Redis (uv workspace member) |
| `apps/web` | Next.js 15 App Router, TS strict, Tailwind, shadcn/ui |
| `packages/schemas` | OpenAPI spec + generated TypeScript client — the only way web calls the API |

## Make targets

| Target | Does |
|---|---|
| `make setup` | Install all JS and Python dependencies |
| `make db-up` / `make db-down` | Start/stop dockerized Postgres + Redis |
| `make db-migrate` | Apply Alembic migrations |
| `make schema-gen` | Re-export OpenAPI spec and regenerate the TS client |
| `make dev` | Databases + all dev servers |
| `make verify` | ruff, mypy, eslint, tsc, pytest, vitest, next build — green or it didn't happen |

## The kernel seal

CI runs two jobs on every push/PR: `verify` (the same `make verify` you run
locally, against real dockerized Postgres + Redis) and `kernel-seal`, which
fails any change whose diff touches both `apps/api/app/kernel/` and
`apps/api/app/selfharness/`. The loop may rewrite its harness. It may never
rewrite its judge.

See `CLAUDE.md` for the full house rules.
