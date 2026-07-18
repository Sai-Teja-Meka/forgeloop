"""The Redis token bucket: unit tests with an injected clock (no sleeps), and
the endpoint behavior — clean 429s with Retry-After."""

import uuid

import pytest
import redis.asyncio as aioredis

from app.billing.plans import PLANS, RateLimit
from app.ratelimit import RedisTokenBucket
from app.settings import get_settings
from tests.conftest import ClientFactory, RagFakes


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def bucket() -> RedisTokenBucket:
    client = aioredis.from_url(get_settings().redis_url)  # type: ignore[no-untyped-call]
    return RedisTokenBucket(client)


async def test_bucket_grants_capacity_then_denies_with_retry_after(
    bucket: RedisTokenBucket,
) -> None:
    key = f"test:{uuid.uuid4()}"
    limit = RateLimit(capacity=3, refill_per_second=1.0)
    t0 = 1_000_000_000_000
    for _ in range(3):
        assert await bucket.acquire(key, limit, now_ms=t0) == -1
    wait = await bucket.acquire(key, limit, now_ms=t0)
    assert wait == 1000  # one token exists exactly one second from now


async def test_bucket_refills_over_time_up_to_capacity(bucket: RedisTokenBucket) -> None:
    key = f"test:{uuid.uuid4()}"
    limit = RateLimit(capacity=3, refill_per_second=1.0)
    t0 = 2_000_000_000_000
    for _ in range(3):
        assert await bucket.acquire(key, limit, now_ms=t0) == -1
    # 2.5 seconds later: 2.5 tokens accrued — two grants, then a denial that
    # asks for the remaining half token.
    later = t0 + 2500
    assert await bucket.acquire(key, limit, now_ms=later) == -1
    assert await bucket.acquire(key, limit, now_ms=later) == -1
    assert await bucket.acquire(key, limit, now_ms=later) == 500
    # Long idle refills to capacity, never beyond.
    much_later = t0 + 60_000
    for _ in range(3):
        assert await bucket.acquire(key, limit, now_ms=much_later) == -1
    assert await bucket.acquire(key, limit, now_ms=much_later) > 0


async def test_query_endpoint_returns_429_with_retry_after(
    rag: RagFakes, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        PLANS,
        "free",
        PLANS["free"].model_copy(
            update={"query_rate": RateLimit(capacity=2, refill_per_second=0.1)}
        ),
    )
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "R", "mode": "docs_qa"})
    workspace_id = response.json()["id"]

    for question in ("one?", "two?"):
        ok = await client.post(f"/workspaces/{workspace_id}/query", json={"question": question})
        assert ok.status_code == 200

    limited = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "three?"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    detail = limited.json()["detail"]
    assert detail["error"] == "rate_limited"
    assert detail["endpoint"] == "query"
    assert detail["retry_after_seconds"] == int(limited.headers["Retry-After"])
