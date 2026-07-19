"""GET /metrics — aggregate operational counters.

Deliberately outside the user-auth wall (it serves no tenant data — only
process-wide totals), but NOT outside all auth: when FORGELOOP_METRICS_TOKEN
is set, callers must present it as a bearer token or X-Metrics-Token. Unset
means open, so a production deployment MUST set the token or firewall this
route (documented in README + .env.example).

The payload carries the closed counter vocabulary only; no org, user, or
workspace identifier ever reaches it.
"""

import hmac

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel

from app.obs import read_counters
from app.settings import get_settings

router = APIRouter(tags=["metrics"])


class MetricsOut(BaseModel):
    counters: dict[str, int]
    # The alert condition operators wire to their monitoring: lost traces above
    # this in a window means the miner is starving, not the workspace healthy.
    trace_loss_alert_threshold: int


@router.get("/metrics")
async def metrics(
    authorization: str | None = Header(default=None),
    x_metrics_token: str | None = Header(default=None),
) -> MetricsOut:
    settings = get_settings()
    expected = settings.metrics_token
    if expected is not None:
        bearer = ""
        if authorization and authorization.lower().startswith("bearer "):
            bearer = authorization[7:]
        presented = x_metrics_token or bearer
        if not presented or not hmac.compare_digest(presented, expected):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, detail="metrics token required"
            )
    return MetricsOut(
        counters=await read_counters(),
        trace_loss_alert_threshold=settings.trace_loss_alert_threshold,
    )
