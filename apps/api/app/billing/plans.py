"""The three plans, as data. Caps and rates live here, never inline in routes.

Free ships the taste of the loop (one workspace, capped traces, the weekly
scheduled run); Pro sells the loop itself (metered traces, on-demand runs);
Team sells governance (seats + the human-gate review workflow the sealed
gate's tier policy feeds).
"""

from pydantic import BaseModel, Field

from app.models import PlanName


class RateLimit(BaseModel, frozen=True):
    """Token bucket parameters: burst capacity + steady refill."""

    capacity: int = Field(ge=1)
    refill_per_second: float = Field(gt=0.0)


class Plan(BaseModel, frozen=True):
    name: PlanName
    # None = unlimited (Pro/Team traces are metered, not capped).
    max_workspaces: int | None
    traces_per_period: int | None
    on_demand_loop: bool
    review_proposals: bool
    included_seats: int
    query_rate: RateLimit
    loop_rate: RateLimit


PLANS: dict[PlanName, Plan] = {
    "free": Plan(
        name="free",
        max_workspaces=1,
        traces_per_period=500,
        on_demand_loop=False,  # the weekly scheduled run is the free loop
        review_proposals=False,
        included_seats=1,
        query_rate=RateLimit(capacity=30, refill_per_second=0.5),
        loop_rate=RateLimit(capacity=1, refill_per_second=1 / 3600),
    ),
    "pro": Plan(
        name="pro",
        max_workspaces=None,
        traces_per_period=None,
        on_demand_loop=True,
        review_proposals=False,
        included_seats=1,
        query_rate=RateLimit(capacity=120, refill_per_second=2.0),
        loop_rate=RateLimit(capacity=10, refill_per_second=10 / 3600),
    ),
    "team": Plan(
        name="team",
        max_workspaces=None,
        traces_per_period=None,
        on_demand_loop=True,
        review_proposals=True,
        included_seats=5,
        query_rate=RateLimit(capacity=240, refill_per_second=4.0),
        loop_rate=RateLimit(capacity=20, refill_per_second=20 / 3600),
    ),
}
