"""Redis token-bucket rate limiting for the hot endpoints (query, loop run).

One bucket per (endpoint, org), parameters from the org's plan. The bucket
math runs atomically in a Lua script with the clock injected as an argument,
so the algorithm is unit-testable without sleeping. Denials are clean 429s
with a Retry-After header.
"""

import math
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

import redis.asyncio as aioredis
from fastapi import Depends, HTTPException

from app.auth import CurrentUserDep
from app.billing.entitlements import plan_for, resolve_billing
from app.billing.plans import RateLimit
from app.db import SessionDep
from app.settings import get_settings
from app.tenancy import WorkspaceDep

RateLimitedEndpoint = Literal["query", "loop_run"]

# KEYS[1] bucket; ARGV: capacity, refill/s, now_ms, cost.
# Returns -1 when a token was taken, else the milliseconds until one exists.
_TOKEN_BUCKET_LUA = """
local capacity = tonumber(ARGV[1])
local refill = tonumber(ARGV[2])
local now_ms = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local state = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(state[1])
local ts = tonumber(state[2])
if tokens == nil or ts == nil or now_ms < ts then
  tokens = capacity
  ts = now_ms
end
tokens = math.min(capacity, tokens + (now_ms - ts) / 1000.0 * refill)
local result = -1
if tokens < cost then
  result = math.ceil((cost - tokens) / refill * 1000.0)
else
  tokens = tokens - cost
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now_ms)
redis.call('PEXPIRE', KEYS[1], 3600000)
return result
"""


class RedisTokenBucket:
    """Thin, injectable-clock wrapper over the Lua bucket."""

    def __init__(self, client: "aioredis.Redis") -> None:
        self._script = client.register_script(_TOKEN_BUCKET_LUA)

    async def acquire(
        self, key: str, limit: RateLimit, *, now_ms: int | None = None, cost: float = 1.0
    ) -> int:
        """-1 when granted; otherwise milliseconds until retry could succeed."""
        if now_ms is None:
            now_ms = time.time_ns() // 1_000_000
        result = await self._script(
            keys=[key], args=[limit.capacity, limit.refill_per_second, now_ms, cost]
        )
        return int(result)


_client: "aioredis.Redis | None" = None
_bucket: RedisTokenBucket | None = None


def get_token_bucket() -> RedisTokenBucket:
    """One redis client + registered script per process."""
    global _client, _bucket
    if _bucket is None:
        _client = aioredis.from_url(get_settings().redis_url)  # type: ignore[no-untyped-call]
        _bucket = RedisTokenBucket(_client)
    return _bucket


TokenBucketDep = Annotated[RedisTokenBucket, Depends(get_token_bucket)]


def rate_limit(endpoint: RateLimitedEndpoint) -> Callable[..., Awaitable[None]]:
    """Dependency: take one token from the caller org's bucket or 429.

    Depends on the workspace first so cross-tenant probes keep seeing 404 —
    a foreign org must not learn a workspace exists from a 429 either.
    """

    async def check(
        workspace: WorkspaceDep,
        user: CurrentUserDep,
        session: SessionDep,
        bucket: TokenBucketDep,
    ) -> None:
        plan = plan_for(await resolve_billing(session, user.org_id))
        limit = plan.query_rate if endpoint == "query" else plan.loop_rate
        wait_ms = await bucket.acquire(f"ratelimit:{endpoint}:{user.org_id}", limit)
        if wait_ms >= 0:
            retry_after = max(1, math.ceil(wait_ms / 1000))
            raise HTTPException(
                429,
                detail={
                    "error": "rate_limited",
                    "endpoint": endpoint,
                    "plan": plan.name,
                    "retry_after_seconds": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )

    return check
