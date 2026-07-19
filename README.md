# Forgeloop

A multi-tenant SaaS RAG platform whose per-workspace **harness** (retrieval
parameters, prompt blocks, routing rules — stored as data in `harness.yaml`)
improves itself via a trace-mining → proposal → validation loop. The evaluator
and promotion gate live in a **sealed kernel** the self-improvement loop can
never modify. A workspace's version only ticks when a validated improvement
lands: no improvement, no time passes.

Every other RAG tool ships static. Forgeloop ships a gradient.

## The fusion

Forgeloop fuses two things every other RAG tool keeps apart: the retrieval
pipeline that answers questions, and a control loop that rewrites that
pipeline's own configuration to answer them better. The loop mines real traces
for weaknesses, proposes a bounded change to the workspace's harness, and
proves it in an arena before promoting — yet it is judged by a **sealed kernel
it can never edit**, so it improves itself without ever being able to lower its
own bar. A workspace's version number is therefore a count of *validated
improvements*: when nothing gets better, no time passes.

## Architecture

```mermaid
flowchart LR
  W[Next.js web] -->|typed client| API
  subgraph API[FastAPI api]
    RT["routes: /query · /evaluate · /loop"]
    H[harness ledger]
    K[["sealed kernel<br/>pipeline · evaluator · gate"]]
    RT --> K
  end
  subgraph WK[arq worker]
    ING[ingest]
    LOOP["loop: mine → propose → arena → gate"]
  end
  PG[("Postgres + pgvector")]
  RD[("Redis: queues · rate limits")]
  K --> PG
  RT -. "trace (fire-and-forget)" .-> RD --> WK
  ING --> PG
  LOOP -->|reads traces| PG
  LOOP -->|"calls, never edits"| K
  LOOP -->|"promotes → new version"| H --> PG
```

The kernel is the trust boundary: the loop (in `selfharness/`) may *call* it
but CI fails any change that touches both `kernel/` and `selfharness/`.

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
the generated typed client and should show `db: ok` and `redis: ok`. Visit
`/workspaces` to create, rename, and delete workspaces (dev auth bypass —
see below). Run `make seed-demo` for a living demo workspace (corpus
ingested, mixed-rating traces, two completed promotions) so the **Evolution**
page is alive on first login.

## Deploy

Two scripted paths, both documented command-by-command:

- **Self-host** → [docs/deploy-selfhost.md](docs/deploy-selfhost.md): one VM,
  `docker-compose.prod.yml`, Caddy with automatic TLS, nightly `pg_dump`.
- **Managed** → [docs/deploy-managed.md](docs/deploy-managed.md): Vercel (web)
  + Fly.io (api + worker) + Neon (pgvector) + Upstash (redis), deployed on
  version tags through a migration + healthcheck gate.

Both bake the embedding model into the image (no production cold-start
download), stamp the git sha into `/healthz` and the web footer, refuse the
dev-auth-bypass and canned provider under `FORGELOOP_ENV=production`, and
require an explicit `/metrics` posture (token-gated or firewalled).

## The RAG pipeline (keyless local dev)

Document ingestion runs as an arq job: upload -> blob store -> parse ->
chunk -> embed (fastembed, bge-small-en-v1.5) -> pgvector rows. Queries run
the sealed-kernel pipeline using the workspace's ACTIVE harness version
(seeded at creation from its mode template, `apps/api/app/modes/*.yaml` —
all five default to local ollama, so no API keys are needed); every answer
carries `harness_version` in its metadata. Start the worker next to
`make dev`:

```sh
cd apps/worker && uv run arq worker.main.WorkerSettings
```

The worker needs the same `FORGELOOP_*` env as the API. If the API and worker
run from different working directories, set `FORGELOOP_BLOB_DIR` to an
absolute path so both see the same blob store. Then, with
[ollama](https://ollama.com) running and `llama3.2` pulled:

```sh
curl -X POST :8000/workspaces -H 'content-type: application/json' \
     -d '{"name":"Docs","mode":"docs_qa"}'                       # -> id
curl -X POST :8000/workspaces/<id>/documents -F 'file=@notes.md' # -> 202
curl :8000/workspaces/<id>/documents/<doc_id>                    # poll: pending -> processing -> ready
curl -X POST :8000/workspaces/<id>/query -H 'content-type: application/json' \
     -d '{"question":"..."}'                                     # cited answer + usage
```

First ingest downloads the ~130 MB embedding model from Hugging Face. On
machines with TLS interception (corporate CAs), that download can fail with
`CERTIFICATE_VERIFY_FAILED`; pre-download once via the OS trust store:

```sh
cd apps/api && uv pip install truststore && uv run python -c \
  "import truststore; truststore.inject_into_ssl(); \
   from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
```

## The harness (versioned, whitelisted)

Everything the future self-improvement loop may touch lives in a
per-workspace `harness` — data, never code. Versions are immutable rows in
`harness_versions`; the workspace's `active_harness_version` pointer decides
what the pipeline runs, and rollback is just pointing it at an older row.

The whitelist is enforced from one source of truth: the kernel `Harness`
type (`extra="forbid"`, bounds, length caps) validates every create request,
and `apps/api/app/harness/harness.schema.json` is DERIVED from that type for
external consumers. Never hand-edit the schema file — regenerate it with
`make harness-schema` after changing the kernel type; a test fails CI
whenever the two drift. Next to it,
`apps/api/app/harness/harness.inert.json` machine-readably lists the knobs
that are currently inert (globally, or conditionally — e.g. `temperature`
when `provider == anthropic`); the Prompt-7 proposer must consult it before
proposing changes.

Endpoints (all under `/workspaces/{id}/harness`): `GET` active config,
`GET /versions` history, `GET /versions/{n}` one snapshot, `GET /diff`
key-level diff between two versions, `POST` create the next version
(does not activate), `POST /activate` move the pointer. The web app's
per-workspace **Harness** page shows the active config, history with
one-click rollback, and a side-by-side diff viewer.

## The trace ledger

Every query leaves a structured, replayable trace: harness version, mode,
raw/rewritten query, retrieved chunk ids + scores, prompt hash, answer,
citations, and provider accounting. Traces reference chunk ids and NEVER
copy document text. Writing is fire-and-forget — the row is enqueued into
arq after the response is sent, so tracing can never slow or break an
answer; a dead queue only costs the trace and logs loudly.

Feedback: `POST /traces/{id}/feedback` with `{rating: up|down, correction?,
missed_source?}` — one row per trace per user, upserted. Read traces via
`GET /workspaces/{id}/traces` (filter by `rating`, `harness_version`,
`since`/`until`) and `GET /workspaces/{id}/traces/{trace_id}`; the web app's
**Traces** page shows the filterable list with a full-record drawer.

![The Traces page with a trace open in its full-record drawer: raw and rewritten query, answer, citations, retrieved chunk ids and scores, generation accounting, prompt hash, and the user's thumbs-down feedback with a correction.](docs/images/traces-drawer.png)

Retention: the worker's daily cron deletes traces older than
`FORGELOOP_TRACE_TTL_DAYS` (default 90). Because traces are ephemeral,
anything long-lived (golden items, future weakness reports) SNAPSHOTS what it
needs from a trace — never references it.

## Golden sets + the sealed evaluator

Every workspace carries a **golden set**: questions it must keep answering
well, each with optional expected facts, required source documents, and
forbidden claims. Three creation paths:

- **manual** — `POST /workspaces/{id}/golden-items` (active immediately);
- **canonize** — `POST /workspaces/{id}/traces/{trace_id}/canonize` snapshots
  a thumbs-up trace (question, answer, cited documents) into an active canon
  item;
- **regression drafts** — a thumbs-down automatically drafts an item into the
  review queue (`status=pending_review`, the bad answer as a forbidden claim,
  the correction as an expected fact); a human confirms it with
  `POST /workspaces/{id}/golden-items/{item_id}/confirm`.

`POST /workspaces/{id}/evaluate` replays every active item against the active
harness through the **sealed evaluator** (`kernel/evaluator.py`):
deterministic checks first (citations present and resolving, required docs
cited, expected facts via lexical+fuzzy match, forbidden claims absent,
kernel-owned latency/cost budgets), then an LLM judge running the pinned
rubric `kernel/rubrics/judge_v1.txt` at temperature 0 (provider/model from
`FORGELOOP_JUDGE_PROVIDER`/`FORGELOOP_JUDGE_MODEL`, ollama by default). Every
report embeds `evaluator_config_hash` — reports with different hashes are
never comparable, enforced in code. The rubric itself is sha256-pinned by
`tests/test_rubric_pin.py`; editing it fails CI until a human updates the pin.
The web app's **Evaluation** page manages the golden set, the review queue,
and the report history.

## The self-improvement loop

`POST /workspaces/{id}/loop/run` enqueues one full pass onto the worker
(bulk replays never run on the request path): **mine** → **propose** →
**arena** → **gate**.

- **Mine** — recent traces of the ACTIVE harness version are classified
  (`retrieval_miss`, `wrong_answer`, `uncited_answer`, `thumbs_down`) into
  `weakness_reports` whose exemplars SNAPSHOT query text, answer summaries,
  and prompt hashes — trace ids inside are breadcrumbs, never dependencies.
- **Propose** — heuristics turn the top weakness into one bounded harness
  change. `harness.inert.json` is law: globally inert knobs, conditionally
  inert knobs under their condition (evaluated against the EFFECTIVE
  post-override harness), and `applies_at: ingest` keys are all excluded.
  Every candidate revalidates through the kernel `Harness` whitelist.
- **Arena** — candidate and incumbent replay the active golden set plus the
  weakness exemplars INTERLEAVED (A,B,A,B…, same machine, same session) after
  one unmeasured warm-up pair, both sides built through the same
  settings-override path production queries use. Before scoring an incumbent
  replay of a traced query, the prompt is recomputed through `build_prompt`
  and must reproduce the stored trace hash — a mismatch aborts the run loudly
  (`status=aborted`), because the corpus or harness moved and the comparison
  would be fiction.
- **Gate** (`kernel/gate.py`, inside the seal) — `assert_comparable` on both
  sides' `evaluator_config_hash` first; then a paired bootstrap on QUALITY
  components only (budget checks are stripped, so environmental noise can
  never manufacture significance); canon items get zero-regression
  protection; latency/cost are separate median pass/fail budget gates
  measured after warm-up. A passing run then gets a **promotion tier**,
  classified inside the seal from the actual harness diff: knob-only changes
  land themselves (verdict `promote` — a new version, `created_by="loop"`,
  pointer moved); any `prompt.*` change or `generation.provider`/`model` swap
  returns `queue_for_human` — the proposal parks as `pending_review` until a
  human `POST …/proposals/{id}/approve`s (or `/reject`s) it. Rollback stays
  one click either way.

Artifacts are browsable (`GET …/loop/runs`, `…/weakness-reports`,
`…/proposals`) and the web app's per-workspace **Loop** page shows runs,
verdicts (tier, p-value, mean delta, budget gates, canon regressions), mined
weaknesses, and the review queue with approve/reject.

![The Loop page's review queue: a `prompt.answer_rules` change the arena validated but the sealed gate parked for a human, with Approve & activate / Reject controls; below it, two knob-only `retrieval.top_k` proposals that landed themselves (promoted).](docs/images/loop-review-queue.png)

## The Evolution page

![The Evolution page: the version clock reading v3 ("2 validated improvements"), a banner for the one proposal awaiting human review, the sealed evaluator's score curve rising across versions (0.58 → 0.74 → 0.86), the version-tick timeline, and the weakness heatmap.](docs/images/evolution.png)

Versioning-as-entropy is the product's signature, and **Evolution** is its
demo screen: time is measured in version ticks (validated improvements),
never calendar dates — those appear only as small secondary labels. Each tick
is a card: what changed (key-level diff), why (weakness pattern + rationale),
the arena evidence (quality delta, p-value, budgets, canon), and who landed
it (loop / human-approved / manual edit). Above the timeline: the eval-score
curve across versions and a weakness heatmap (kind × pipeline stage, sized in
exemplars). When the loop keeps running without a promotion, the page says so
— a calm "time is standing still" banner with concrete restarts — and a fresh
workspace gets a designed zero-state, never a blank page. The review queue
stays on the Loop page (exactly one queue surface); Evolution links to it.

The page is read-only over the existing APIs. `make e2e` seeds a demo
workspace (`apps/api/scripts/seed_demo.py`) and drives the acceptance flow
with Playwright: two ticks render, a tick card opens, a queued proposal is
approved on the Loop page, and the version clock ticks.

## Plans, metering, and API keys

Three plans, defined as data (`app/billing/plans.py`): **Free** (1 workspace,
capped traces/month, the weekly scheduled loop), **Pro** (metered traces,
on-demand loop runs), **Team** (seats + the human-gate review workflow the
sealed gate's tier policy feeds). Stripe webhooks (`POST /webhooks/stripe`,
signature-verified) are the ONLY writer of the `org_billing` entitlements
table, and `require_entitlement(feature)` is the ONLY way any route checks a
plan — denials are clean 402s carrying `{feature, plan, used, limit,
upgrade_to, billing_url}`. Usage counters key on the org's billing-period
anchor, so caps reset exactly at period boundaries; query and loop-run ride
Redis token buckets that 429 with `Retry-After`.

Workspace **API keys** (`flk_…`, sha256 at rest, prefix-identifiable,
revocable; managed on each workspace's Keys page) grant programmatic access
to exactly two routes: `POST /query` and `POST /traces/ingest`. The ingest
endpoint is the wedge: it accepts EXTERNAL execution traces conforming to
our trace schema, so any agent's executions can enter the ledger (browsable,
feedback-able, canonizable). External traces are **minable, never
replayable**: the miner clusters them as weakness fuel via user feedback,
while the arena's shadow-sampler excludes them from replay sets — a foreign
prompt can never survive the incumbent replay-fidelity check. The web app's
**Billing** page shows plan + usage bars and drives Stripe Checkout/portal;
**Settings** shows the org at a glance.

## Layout

| Path | What it is |
|---|---|
| `apps/api` | FastAPI + SQLAlchemy 2 + Alembic (Python 3.12, uv workspace member) |
| `apps/api/app/kernel` | The sealed kernel — see its README for the seal rules |
| `apps/api/app/selfharness` | The self-improvement loop — may never write into `kernel/` |
| `apps/worker` | arq worker on Redis (uv workspace member; runs the api package's ingest job) |
| `apps/api/app/modes` | The five ragai modes as YAML harnesses — data, not code |
| `apps/api/app/harness` | Versioned harness: derived JSON Schema + inert-knob sidecar, ledger service, key-level diff |
| `apps/api/app/traces.py` | Trace ledger: async post-response writes + TTL cleanup |
| `apps/web` | Next.js 15 App Router, TS strict, Tailwind, shadcn/ui |
| `packages/schemas` | OpenAPI spec + generated TypeScript client — the only way web calls the API |

## Make targets

| Target | Does |
|---|---|
| `make setup` | Install all JS and Python dependencies |
| `make doctor` | Preflight: docker daemon, dev DB, redis, ollama, venv path sanity. Run it at the start of a session — this build has absorbed a Docker outage and a folder rename |
| `make db-up` / `make db-down` | Start/stop dockerized Postgres + Redis |
| `make db-migrate` | Apply Alembic migrations |
| `make schema-gen` | Re-export OpenAPI spec and regenerate the TS client |
| `make harness-schema` | Regenerate the derived harness JSON Schema from the kernel type |
| `make dev` | Databases + all dev servers |
| `make verify` | ruff, mypy, eslint, tsc, pytest, vitest, next build — green or it didn't happen. Builds web into `.next-verify`, so it is safe to run beside a live dev server. Fast: the `tribulation`-marked adversarial suites are excluded |
| `make e2e` | Seeded Playwright run over real api+web+worker: the Evolution demo and the golden journey |
| `make tribulation` | The adversarial gauntlet: `doctor` first, then upload-abuse, SSRF, prompt-injection, and authz-property suites plus the golden-journey + guard-demo e2e. Heavy; nightly + release tags in CI, never per-commit |
| `make k6-smoke` | Load-smoke `POST /query` against a seeded Team org (see `docs/perf.md`) |

## The gauntlet (adversarial hardening)

Before anything ships it faces the gauntlet: hostile users, hostile documents,
hostile luck. `make tribulation` (nightly + on release tags) runs the suites
tagged `tribulation`, kept out of `make verify` so the per-commit path stays
fast:

- **Upload abuse** — content is sniffed by magic bytes, never trusted by
  extension; docx decompression bombs are caught before inflation; PDFs are
  page-capped. Malicious fixtures are checked in (generated by a diffable
  script).
- **SSRF** — from-URL ingestion (news mode) allows only http/https, rejects a
  host if ANY resolved address is non-public (defeats DNS rebinding), pins the
  connection to the validated IP, and re-validates every redirect hop.
- **Prompt injection** — a hostile document never leaks into the system
  message and forged data-fence sentinels never break the fence; the loop's
  own reading path (miner summaries, and post-v1 an LLM proposer) fences
  external text through the SAME `fence_untrusted` primitive; and a
  fully-steered proposer still cannot escape the schema whitelist, the inert
  law, or the sealed tier gate (defense in depth, demonstrated).
- **Authz property tests** — randomized cross-tenant probes assert 404-not-403
  with byte-identical bodies and zero data leakage, across API-key and
  entitlement surfaces (foreign/revoked keys; a 402 never precedes a tenancy
  404; 429s carry Retry-After).

Every guard has a test that fails when the guard is removed — see the two
demonstrations in the Prompt-10 session notes (docx bomb guard; miner
fencing).

## Observability

Request ids are minted or accepted at the edge, bound into every log line, and
threaded across the arq boundary so a worker-written trace correlates with its
originating query. `GET /metrics` exposes aggregate counters (no tenant ids) —
including `traces_lost_total`, the alert signal that a starving miner is not a
healthy quiet workspace — gated by `FORGELOOP_METRICS_TOKEN` (unset = open;
production must set it or firewall the route). Sentry and OpenTelemetry are
opt-in extras: no-ops unless configured and installed.

## Auth and tenancy

Identity is **Clerk**: the web app signs users in with Clerk components, the
API verifies Clerk session JWTs (RS256 via the instance JWKS) and resolves a
`CurrentUser (user_id, org_id, role)`. Users, organizations, and memberships
are mirrored just-in-time into Postgres; workspaces belong to an organization
and every query is org-scoped. Cross-tenant access to a workspace returns
**404, not 403** — existence is never leaked across tenants.

Two ways to run it:

- **Keyless (default dev/CI):** set `FORGELOOP_DEV_AUTH_BYPASS=1` on the API
  (see `.env.example`); it injects a fake identity (`user_dev`/`org_dev`/
  `owner`, selectable via `X-Dev-User-Id`/`X-Dev-Org-Id`/`X-Dev-Role`
  headers). The web app detects the missing Clerk key and runs the same UI
  against the bypass. Refused when `FORGELOOP_ENV=production`.
- **Real Clerk:** set `FORGELOOP_CLERK_ISSUER`,
  `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, and `CLERK_SECRET_KEY` from your Clerk
  instance and leave the bypass off.

**The test-wall** (`apps/api/tests/test_wall.py` + `apps/api/app/wall.py`)
introspects the live route table in CI: every route except `/healthz` and
`/webhooks/*` must declare the auth dependency, and every workspace-scoped
route is probed across two orgs and must 404 identically to a nonexistent
workspace. An unprotected route fails the suite by construction.

## The kernel seal

CI runs two jobs on every push/PR: `verify` (the same `make verify` you run
locally, against real dockerized Postgres + Redis) and `kernel-seal`, which
fails any change whose diff touches both `apps/api/app/kernel/` and
`apps/api/app/selfharness/`. The loop may rewrite its harness. It may never
rewrite its judge.

See `CLAUDE.md` for the full house rules.
