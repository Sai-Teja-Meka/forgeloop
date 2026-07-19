# Deploy: managed (Vercel + Fly.io + Neon + Upstash)

The serverless-ish path: **Vercel** hosts the Next web app, **Fly.io** runs the
API and the worker (the shared Python image, model baked), **Neon** is Postgres
with pgvector, **Upstash** is Redis. A version tag triggers
`.github/workflows/deploy.yml`, which migrates behind a gate and confirms the
new sha is live before rolling out the worker and web.

> **Provenance note.** The workflow and Fly/Vercel configs are authored and
> shape-validated here; a live tagged deploy needs the external accounts and
> secrets below. The **dry run** (`workflow_dispatch` with `dry_run=true`)
> validates the Fly configs without deploying and is the documented,
> runnable-without-infra path (Prompt 11 acceptance).

## 1. Provision the managed pieces (once)

```bash
# Neon: a Postgres project with pgvector.
#   In the Neon SQL editor:  CREATE EXTENSION IF NOT EXISTS vector;
#   Copy the pooled connection string; convert scheme to asyncpg:
#     postgresql+asyncpg://USER:PASS@HOST/DB?ssl=require
#
# Upstash: a Redis database. Copy the rediss:// URL.
#
# Fly: two apps, from this repo root.
flyctl apps create forgeloop-api
flyctl apps create forgeloop-worker
```

## 2. Set secrets (never in fly.toml or the repo)

```bash
common() { flyctl secrets set --app "$1" \
  FORGELOOP_DATABASE_URL="postgresql+asyncpg://…neon…?ssl=require" \
  FORGELOOP_REDIS_URL="rediss://…upstash…" \
  FORGELOOP_CLERK_ISSUER="https://your-app.clerk.accounts.dev" \
  FORGELOOP_LLM_PROVIDER="anthropic" FORGELOOP_LLM_MODEL="claude-sonnet-5" \
  FORGELOOP_ANTHROPIC_API_KEY="sk-ant-…" \
  FORGELOOP_JUDGE_PROVIDER="anthropic" FORGELOOP_JUDGE_MODEL="claude-sonnet-5" \
  FORGELOOP_STRIPE_SECRET_KEY="sk_live_…" \
  FORGELOOP_STRIPE_WEBHOOK_SECRET="whsec_…" \
  FORGELOOP_WEB_BASE_URL="https://app.your-domain.com" \
  FORGELOOP_METRICS_TOKEN="$(openssl rand -hex 24)"; }
common forgeloop-api
common forgeloop-worker
```

`FORGELOOP_ENV=production` is set in both fly.toml `[env]` blocks, so the
production tripwires are active: the app refuses `dev_auth_bypass` and the
`canned` provider (asserted in `apps/api/tests/test_production_tripwires.py`).

## 3. The /metrics decision (amendment 3 — pick one, don't skip)

Fly gives each app a public URL, so `/metrics` is internet-reachable by
default. On the managed path there is no edge proxy 404'ing it, therefore:

- **Set `FORGELOOP_METRICS_TOKEN`** (done in §2) — the route then requires
  `X-Metrics-Token`. This is the required posture for the managed path.

Do not deploy the managed path with `FORGELOOP_METRICS_TOKEN` unset: that
leaves aggregate counters publicly readable. The counters carry no tenant
data, but an open operational endpoint is still not something we ship.

## 4. GitHub secrets for the workflow

`FLY_API_TOKEN` (`flyctl tokens create deploy`), plus `VERCEL_TOKEN`,
`VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` for the web job.

## 5. Vercel (web)

Import the repo in Vercel; set the root to `apps/web`, framework Next.js. Env:
`NEXT_PUBLIC_API_URL=https://forgeloop-api.fly.dev`,
`NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY`. The workflow injects
`NEXT_PUBLIC_GIT_SHA` at build so the footer stamp matches the release.

## 6. Deploy

**Dry run (no infra needed):** Actions → deploy → Run workflow → `dry_run: true`.
The api/worker jobs run `flyctl config validate` and the web job logs a skip —
proving the pipeline shape without touching production.

**Real release:**

```bash
git tag v0.1.0 && git push origin v0.1.0
```

The workflow then, in order:
1. `deploy-api` — `flyctl deploy` runs `alembic upgrade head` as the Fly
   `release_command` (the migration gate: a failed migration aborts the
   deploy, old version keeps serving), then polls `/healthz` until it reports
   `status:ok` on the tag's sha (the healthcheck gate).
2. `deploy-worker` — only after the API is healthy, so it never queries a
   schema the migration gate did not create.
3. `deploy-web` — Vercel prebuilt production deploy.

## 7. Post-deploy smoke

```bash
curl -fsS https://forgeloop-api.fly.dev/healthz | jq   # status ok, git_sha = tag sha
curl -fsS https://app.your-domain.com | grep -o 'v[0-9.]* · [0-9a-f]*'
# Stripe webhook: point the dashboard endpoint at
#   https://forgeloop-api.fly.dev/webhooks/stripe  (signing secret from §2)
```
