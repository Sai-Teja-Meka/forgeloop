"""arq worker entrypoint.

Run with: uv run arq worker.main.WorkerSettings

Task functions live in the api package (forgeloop-api workspace dependency);
this module only registers them. The worker must see the same FORGELOOP_*
environment as the API (database, redis, blob dir).
"""

from typing import Any

import structlog
from arq.connections import RedisSettings

from app.db import get_engine
from app.ingest import ingest_document
from worker.settings import get_settings

log = structlog.get_logger()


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

    functions = [health_check, ingest_document]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_shutdown = on_shutdown
    # The first ingest may download the ~130 MB embedding model; be generous.
    job_timeout = 600
