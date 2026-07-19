"""Liveness/readiness endpoint reporting dependency health."""

from typing import Literal

import structlog
from fastapi import APIRouter
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text

from app import __version__
from app.db import get_engine
from app.settings import get_settings

router = APIRouter()
log = structlog.get_logger()

DependencyStatus = Literal["ok", "fail"]


class HealthzResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    git_sha: str
    db: DependencyStatus
    redis: DependencyStatus


async def _check_db() -> DependencyStatus:
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        log.warning("healthz.db_check_failed", exc_info=True)
        return "fail"
    return "ok"


async def _check_redis() -> DependencyStatus:
    client = Redis.from_url(get_settings().redis_url)
    try:
        await client.ping()
    except Exception:
        log.warning("healthz.redis_check_failed", exc_info=True)
        return "fail"
    finally:
        await client.aclose()
    return "ok"


@router.get("/healthz")
async def healthz() -> HealthzResponse:
    db = await _check_db()
    redis = await _check_redis()
    status: Literal["ok", "degraded"] = "ok" if db == "ok" and redis == "ok" else "degraded"
    return HealthzResponse(
        status=status,
        version=__version__,
        git_sha=get_settings().git_sha,
        db=db,
        redis=redis,
    )
