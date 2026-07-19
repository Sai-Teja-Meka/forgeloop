COMPOSE := docker compose -f docker-compose.dev.yml

.PHONY: setup dev verify db-up db-down db-migrate schema-gen doctor k6-smoke tribulation seed-demo

## setup: install all JS and Python dependencies
setup:
	pnpm install
	uv sync --all-packages

## doctor: preflight — docker daemon, dev DB, redis, ollama, venv sanity.
## --no-project keeps it runnable even when the project venv is what's broken.
doctor:
	uv run --no-project scripts/doctor.py

## db-up: start dockerized postgres + redis and wait until healthy
db-up:
	$(COMPOSE) up -d --wait

## db-down: stop the dev databases
db-down:
	$(COMPOSE) down

## db-migrate: apply alembic migrations to the dev database
db-migrate:
	cd apps/api && uv run alembic upgrade head

## schema-gen: export the OpenAPI spec and regenerate the TypeScript client
schema-gen:
	pnpm run schema-gen

## harness-schema: regenerate the derived harness JSON Schema from the kernel Harness type
harness-schema:
	cd apps/api && uv run python scripts/gen_harness_schema.py

## dev: start databases and all app dev servers
dev: db-up
	pnpm turbo run dev

## verify: the done-word — lint, typecheck, tests, builds. Green or it didn't happen.
## NEXT_DIST_DIR keeps verify's next build out of .next so a running dev server
## can never corrupt it (or be corrupted by it). Fast + per-commit: the
## `tribulation`-marked adversarial suites are EXCLUDED here (see the `test`
## script's `-m "not tribulation"`), and stay out of the commit path.
verify:
	NEXT_DIST_DIR=.next-verify pnpm turbo run lint typecheck test build

## tribulation: the adversarial gauntlet — assume hostile users, documents, and
## luck. Checks the ground first (rider 4: begins with doctor), then runs the
## abuse/injection/authz property suites AND the golden-journey + demo e2e over
## the real worker+canned stack. Heavy and slow: nightly + release tags in CI,
## never the per-commit path.
tribulation: doctor db-up db-migrate
	$(COMPOSE) exec -T redis redis-cli flushall
	cd apps/api && uv run pytest -m tribulation -q
	cd apps/web && pnpm exec playwright install chromium && pnpm exec playwright test

## e2e: seeded browser test — Playwright boots api+web, drives the Evolution demo.
## Needs the dev databases; browsers install once and cache.
e2e: db-up db-migrate
	$(COMPOSE) exec -T redis redis-cli flushall
	cd apps/web && pnpm exec playwright install chromium && pnpm exec playwright test

## seed-demo: a LIVING demo workspace (corpus ingested, golden items, mixed
## traces, two completed promotions) so the Evolution page is alive on first
## login. Needs the dev DB up + migrated; uses the real embedder.
seed-demo: db-up db-migrate
	cd apps/api && uv run python scripts/seed_live.py

## k6-smoke: load-smoke POST /query against a seeded Team org (canned provider).
## Requires the API + worker already running with FORGELOOP_LLM_PROVIDER=canned.
## Prefers the k6 binary (infra/k6/query_smoke.js); falls back to the httpx
## driver when k6 is not installed. Truth only — see docs/perf.md.
k6-smoke:
	cd apps/api && uv run python scripts/perf_smoke.py
