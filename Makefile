COMPOSE := docker compose -f docker-compose.dev.yml

.PHONY: setup dev verify db-up db-down db-migrate schema-gen doctor k6-smoke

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
## can never corrupt it (or be corrupted by it).
verify:
	NEXT_DIST_DIR=.next-verify pnpm turbo run lint typecheck test build

## e2e: seeded browser test — Playwright boots api+web, drives the Evolution demo.
## Needs the dev databases; browsers install once and cache.
e2e: db-up db-migrate
	$(COMPOSE) exec -T redis redis-cli flushall
	cd apps/web && pnpm exec playwright install chromium && pnpm exec playwright test

## k6-smoke: load-smoke POST /query against a seeded Team org (canned provider).
## Requires the API + worker already running with FORGELOOP_LLM_PROVIDER=canned.
## Prefers the k6 binary (infra/k6/query_smoke.js); falls back to the httpx
## driver when k6 is not installed. Truth only — see docs/perf.md.
k6-smoke:
	cd apps/api && uv run python scripts/perf_smoke.py
