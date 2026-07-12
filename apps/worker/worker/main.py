"""arq worker entrypoint.

Run with: uv run arq worker.main.WorkerSettings
"""

from typing import Any

import structlog
from arq.connections import RedisSettings

from worker.settings import get_settings

log = structlog.get_logger()


async def health_check(ctx: dict[str, Any]) -> str:
    """No-op task proving the worker consumes jobs; real jobs arrive from Prompt 3."""
    log.info("worker.health_check")
    return "ok"


class WorkerSettings:
    """arq worker configuration."""

    functions = [health_check]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
