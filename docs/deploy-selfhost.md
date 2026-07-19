# Deploy: self-host (single VM, Docker Compose)

A fresh Ubuntu box to a running, TLS-terminated Forgeloop. One Python image
backs the API and the worker; Caddy gets certificates automatically; Postgres,
Redis, and a nightly `pg_dump` run alongside.

> **Provenance note.** The commands below were authored and the compose file
> was validated with `docker compose config` on the dev machine. The image
> builds and the full boot are **documented-expected** for a clean VM — they
> were not run on this repo's dev box, whose corporate TLS interception blocks
> in-container package/model downloads. On a normal VM (public PyPI +
> HuggingFace reachable) they run as written; no TLS-workaround flags are baked
> into any Dockerfile, by design (Prompt 11 amendment 1).

## 0. Prerequisites (fresh Ubuntu 22.04/24.04)

```bash
# Docker Engine + compose plugin
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER" && newgrp docker

# DNS: point both hostnames at this box's public IP (A/AAAA records)
#   app.example.com   -> 203.0.113.10
#   api.example.com   -> 203.0.113.10
# Caddy needs :80 and :443 reachable to solve the ACME challenge.
```

## 1. Get the code and configure

```bash
git clone https://github.com/your-org/forgeloop.git && cd forgeloop
cp .env.prod.example .env.prod
# Fill in .env.prod: domains, a long POSTGRES_PASSWORD, Clerk keys, an LLM
# provider + key, Stripe (optional), and the /metrics decision (see §5).
$EDITOR .env.prod

# Stamp the build with the commit being deployed.
export FORGELOOP_GIT_SHA=$(git rev-parse --short HEAD)
```

## 2. Build and boot

```bash
FORGELOOP_GIT_SHA=$FORGELOOP_GIT_SHA docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

The `api` service runs `alembic upgrade head` before serving, so the schema is
migrated on first boot and every subsequent deploy. The `worker` waits for the
API to be healthy (migrations done) before consuming jobs.

## 3. Smoke test (run these; confirm the shown output)

```bash
# (a) all services healthy
docker compose -f docker-compose.prod.yml ps
#   NAME                      STATUS
#   forgeloop-api-1           Up (healthy)
#   forgeloop-worker-1        Up
#   forgeloop-web-1           Up
#   forgeloop-postgres-1      Up (healthy)
#   forgeloop-redis-1         Up (healthy)
#   forgeloop-caddy-1         Up
#   forgeloop-backup-1        Up

# (b) health endpoint reports the deployed sha
curl -fsS https://api.example.com/healthz | jq
#   { "status": "ok", "version": "0.1.0", "git_sha": "<your sha>",
#     "db": "ok", "redis": "ok" }

# (c) the web app serves, footer shows the same version · sha
curl -fsS https://app.example.com | grep -o 'v0.1.0 · [0-9a-f]*'
```

## 4. Production tripwires MUST fire (Prompt 11 amendment 2 — assert, don't assume)

The image refuses to start in dev-unsafe configurations. Verify the refusals
directly against the production image:

```bash
# dev-auth-bypass is refused under ENV=production
docker compose -f docker-compose.prod.yml run --rm \
  -e FORGELOOP_DEV_AUTH_BYPASS=1 api python -c "from app.settings import Settings; Settings()"
#   ... ValueError: FORGELOOP_DEV_AUTH_BYPASS must not be enabled when ENV=production
#   (non-zero exit — this is the tripwire firing, as intended)

# the deterministic 'canned' provider is refused under ENV=production
docker compose -f docker-compose.prod.yml run --rm \
  -e FORGELOOP_LLM_PROVIDER=canned api python -c "from app.settings import Settings; Settings()"
#   ... ValueError: the 'canned' provider is dev/test only ... (non-zero exit)
```

Both refusals are also covered by `apps/api/tests/test_production_tripwires.py`,
which runs in `make verify`.

## 5. The /metrics decision — one of these MUST be true (amendment 3)

`/metrics` serves aggregate operational counters only (no org, user, or
workspace identifiers). It is exempt from the user-auth wall but **not** from
all auth. Choose exactly one exposure posture:

- **Firewalled (default here):** the Caddyfile returns 404 for `/metrics` at
  the edge, so the public internet never reaches it. An in-cluster Prometheus
  scraper hits `http://api:8000/metrics` on the compose network. Leave
  `FORGELOOP_METRICS_TOKEN` unset.
- **Token-gated:** set `FORGELOOP_METRICS_TOKEN` to a long secret and remove
  the `@metrics` 404 block from `infra/caddy/Caddyfile`. Scrapers must then send
  `X-Metrics-Token: <secret>` (or `Authorization: Bearer <secret>`).

An unguarded, publicly reachable `/metrics` does not ship. The default config
firewalls it; do not weaken that without setting the token.

## 6. Seed a living demo (optional)

```bash
docker compose -f docker-compose.prod.yml exec api python scripts/seed_live.py
```

Creates a demo org + workspace with the fixture corpus ingested, golden items,
mixed-rating traces, and two completed loop promotions, so the Evolution page
is alive on first login. Safe to run once; see `make seed-demo` for local use.

## 7. Backups and restore

The `backup` service writes `forgeloop-<UTC timestamp>.sql.gz` into the
`backups` volume every `BACKUP_INTERVAL_SECONDS` (default daily), keeping the
newest `BACKUP_KEEP` (default 14).

```bash
# list backups
docker compose -f docker-compose.prod.yml exec backup ls -1t /backups

# restore one (stop the API first so nothing writes mid-restore)
docker compose -f docker-compose.prod.yml stop api worker
docker compose -f docker-compose.prod.yml exec -T postgres \
  sh -c 'gunzip -c /backups/forgeloop-<stamp>.sql.gz | psql -U forgeloop forgeloop'
docker compose -f docker-compose.prod.yml start api worker
```

(The `backups` volume is on the same disk as the box — copy dumps off-host for
real disaster recovery.)

## 8. Upgrades

```bash
git pull
export FORGELOOP_GIT_SHA=$(git rev-parse --short HEAD)
FORGELOOP_GIT_SHA=$FORGELOOP_GIT_SHA docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d   # api re-runs migrations
```
