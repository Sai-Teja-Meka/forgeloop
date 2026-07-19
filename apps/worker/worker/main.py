"""arq worker entrypoint.

Run with: uv run arq worker.main.WorkerSettings

Task functions live in the api package (forgeloop-api workspace dependency);
this module only registers them. The worker must see the same FORGELOOP_*
environment as the API (database, redis, blob dir).
"""

from typing import Any

import structlog
from app.db import get_engine
from app.ingest import ingest_document
from app.log import configure_logging
from app.obs import bind_request_id, configure_observability, new_request_id
from app.selfharness.jobs import run_loop, schedule_free_loops
from app.traces import cleanup_traces, write_trace
from arq import cron
from arq.connections import RedisSettings

from worker.settings import get_settings

log = structlog.get_logger()


async def on_startup(ctx: dict[str, Any]) -> None:
    # Same structured logging + opt-in Sentry/OTel as the API. No arg: the
    # observability config reads app.settings (which carries the DSN/OTEL
    # fields), NOT worker.settings (redis-only) — passing the latter would
    # AttributeError on sentry_dsn.
    configure_logging()
    configure_observability()


async def on_job_start(ctx: dict[str, Any]) -> None:
    # Every job gets a correlation id up front; trace writes overwrite it with
    # the originating request's id (see write_trace) so cross-process logs join.
    bind_request_id(new_request_id())


async def health_check(ctx: dict[str, Any]) -> str:
    """No-op task proving the worker consumes jobs."""
    log.info("worker.health_check")
    return "ok"


async def on_shutdown(ctx: dict[str, Any]) -> None:
    # The api package's engine is lazily created inside this worker's loop;
    # dispose it so shutdown doesn't leak pooled connections.
    await get_engine().dispose()


class WorkerSettings:
    """arq worker configuration."""

    functions = [health_check, ingest_document, write_trace, run_loop]
    # Daily retention sweep (FORGELOOP_TRACE_TTL_DAYS); minute pinned off
    # the hour so it never competes with other on-the-hour jobs. The weekly
    # sweep is the free plan's only loop: scheduled, never on demand.
    cron_jobs = [
        cron(cleanup_traces, hour={4}, minute={17}),
        cron(schedule_free_loops, weekday={6}, hour={5}, minute={23}, timeout=3600),
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_startup = on_startup
    on_job_start = on_job_start
    on_shutdown = on_shutdown
    # The first ingest may download the ~130 MB embedding model; be generous.
    job_timeout = 600
