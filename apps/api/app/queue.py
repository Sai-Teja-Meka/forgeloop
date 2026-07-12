"""arq job enqueueing from the API process."""

from typing import Protocol

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.settings import get_settings


class Enqueuer(Protocol):
    async def enqueue(self, job: str, *args: str) -> None: ...


_pool: ArqRedis | None = None


async def get_arq_pool() -> ArqRedis:
    """One lazily-created redis pool per process."""
    global _pool
    if _pool is None:
        _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    return _pool


class ArqEnqueuer:
    async def enqueue(self, job: str, *args: str) -> None:
        pool = await get_arq_pool()
        await pool.enqueue_job(job, *args)
