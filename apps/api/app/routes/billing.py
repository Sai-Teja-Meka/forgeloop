"""Org billing: current plan + usage, Stripe Checkout, and the portal.

Read-only over the entitlements table (webhooks own the writes) plus two
session-creating POSTs. Everything here is scoped to the caller's org —
there is no cross-org surface to leak.
"""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.auth import CurrentUserDep
from app.billing.entitlements import get_usage, period_start, plan_for, resolve_billing
from app.billing.plans import PLANS, Plan
from app.billing.stripe_gateway import StripeNotConfiguredError
from app.db import SessionDep
from app.deps import StripeGatewayDep

router = APIRouter(prefix="/billing", tags=["billing"])


class UsageOut(BaseModel):
    used: int
    limit: int | None


class PlanOut(BaseModel):
    name: str
    max_workspaces: int | None
    traces_per_period: int | None
    on_demand_loop: bool
    review_proposals: bool
    included_seats: int


class BillingOut(BaseModel):
    plan: PlanOut
    status: str
    seats: int
    has_stripe_customer: bool
    period_start: datetime
    period_end: datetime | None
    usage: dict[str, UsageOut]


class CheckoutIn(BaseModel):
    plan: Literal["pro", "team"]


class SessionUrlOut(BaseModel):
    url: str


def _plan_out(plan: Plan) -> PlanOut:
    return PlanOut(
        name=plan.name,
        max_workspaces=plan.max_workspaces,
        traces_per_period=plan.traces_per_period,
        on_demand_loop=plan.on_demand_loop,
        review_proposals=plan.review_proposals,
        included_seats=plan.included_seats,
    )


@router.get("")
async def get_billing(user: CurrentUserDep, session: SessionDep) -> BillingOut:
    now = datetime.now(UTC)
    billing = await resolve_billing(session, user.org_id)
    plan = plan_for(billing)
    anchor = period_start(billing, now)
    return BillingOut(
        plan=_plan_out(plan),
        status=billing.status if billing is not None else "active",
        seats=billing.seats if billing is not None else plan.included_seats,
        has_stripe_customer=billing is not None and billing.stripe_customer_id is not None,
        period_start=anchor,
        period_end=billing.current_period_end
        if billing is not None and billing.status != "canceled"
        else None,
        usage={
            "traces": UsageOut(
                used=await get_usage(session, user.org_id, "traces", now=now),
                limit=plan.traces_per_period,
            ),
            "loop_runs": UsageOut(
                used=await get_usage(session, user.org_id, "loop_runs", now=now),
                limit=None,
            ),
        },
    )


@router.post("/checkout")
async def create_checkout(
    body: CheckoutIn,
    user: CurrentUserDep,
    session: SessionDep,
    gateway_factory: StripeGatewayDep,
) -> SessionUrlOut:
    billing = await resolve_billing(session, user.org_id)
    if plan_for(billing).name == body.plan:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=f"This org is already on the {body.plan} plan"
        )
    try:
        url = await gateway_factory().create_checkout_session(
            org_id=user.org_id,
            plan=body.plan,
            customer_id=billing.stripe_customer_id if billing is not None else None,
        )
    except StripeNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return SessionUrlOut(url=url)


@router.post("/portal")
async def create_portal(
    user: CurrentUserDep, session: SessionDep, gateway_factory: StripeGatewayDep
) -> SessionUrlOut:
    billing = await resolve_billing(session, user.org_id)
    if billing is None or billing.stripe_customer_id is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail="This org has no billing account yet — subscribe first",
        )
    try:
        url = await gateway_factory().create_portal_session(
            customer_id=billing.stripe_customer_id
        )
    except StripeNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return SessionUrlOut(url=url)


# PLANS is exported for the /billing/plans catalog the web pricing UI reads.
@router.get("/plans")
async def list_plans(user: CurrentUserDep) -> list[PlanOut]:
    return [_plan_out(plan) for plan in PLANS.values()]
