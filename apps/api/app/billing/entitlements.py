"""Entitlements: what an org's plan lets it do, checked in exactly one place.

require_entitlement(feature) is THE feature gate - the only sanctioned way to
check a plan anywhere in the API. It reads the webhook-driven org_billing
table (no row = free, by construction; reads never write), joins the usage
counters for capped features, and raises a clean 402 carrying an upgrade
payload when the plan says no.

Workspace-scoped uses resolve the workspace FIRST, so cross-tenant probes
still see the wall's 404 - a foreign caller never learns a workspace exists
by reading a 402 off it.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, CurrentUserDep
from app.billing.plans import PLANS, Plan
from app.db import SessionDep
from app.models import OrgBilling, UsageCounter, UsageMetric, Workspace
from app.tenancy import WorkspaceDep

Feature = Literal["create_workspace", "record_trace", "on_demand_loop", "review_proposals"]


async def resolve_billing(session: AsyncSession, org_id: str) -> OrgBilling | None:
    return (
        await session.execute(select(OrgBilling).where(OrgBilling.org_id == org_id))
    ).scalar_one_or_none()


def plan_for(billing: OrgBilling | None) -> Plan:
    """Canceled subscriptions fall back to free; unknown orgs are free."""
    if billing is None or billing.status == "canceled":
        return PLANS["free"]
    return PLANS[billing.plan]  # type: ignore[index]


def period_start(billing: OrgBilling | None, now: datetime) -> datetime:
    """The usage-period anchor: Stripe's period for paid orgs, the calendar
    month for free ones. Counters key on this, so a new period IS the reset."""
    if (
        billing is not None
        and billing.status != "canceled"
        and billing.current_period_start is not None
        and (billing.current_period_end is None or now < billing.current_period_end)
    ):
        return billing.current_period_start
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def get_usage(
    session: AsyncSession, org_id: str, metric: UsageMetric, *, now: datetime | None = None
) -> int:
    now = now or datetime.now(UTC)
    anchor = period_start(await resolve_billing(session, org_id), now)
    count = (
        await session.execute(
            select(UsageCounter.count).where(
                UsageCounter.org_id == org_id,
                UsageCounter.period_start == anchor,
                UsageCounter.metric == metric,
            )
        )
    ).scalar_one_or_none()
    return count or 0


async def increment_usage(
    session: AsyncSession, org_id: str, metric: UsageMetric, *, now: datetime | None = None
) -> None:
    now = now or datetime.now(UTC)
    anchor = period_start(await resolve_billing(session, org_id), now)
    statement = pg_insert(UsageCounter).values(
        org_id=org_id, period_start=anchor, metric=metric, count=1
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[UsageCounter.org_id, UsageCounter.period_start, UsageCounter.metric],
            set_={"count": UsageCounter.count + 1},
        )
    )


class Entitled(BaseModel, frozen=True):
    """Proof of entitlement, handed to the route that asked."""

    org_id: str
    plan: Plan
    feature: Feature
    used: int | None = None
    limit: int | None = None


def _feature_available(plan: Plan, feature: Feature) -> bool:
    """Could this plan EVER exercise the feature (ignoring current usage)?"""
    if feature == "create_workspace":
        return True  # every plan may create up to its cap
    if feature == "record_trace":
        return True
    if feature == "on_demand_loop":
        return plan.on_demand_loop
    return plan.review_proposals


def _uncapped(plan: Plan, feature: Feature) -> bool:
    if feature == "create_workspace":
        return plan.max_workspaces is None
    if feature == "record_trace":
        return plan.traces_per_period is None
    return _feature_available(plan, feature)


def _payment_required(
    feature: Feature, plan: Plan, *, used: int | None, limit: int | None
) -> HTTPException:
    """The clean 402: what was denied, where the caller stands, and the way up."""
    return HTTPException(
        status.HTTP_402_PAYMENT_REQUIRED,
        detail={
            "error": "entitlement_required",
            "feature": feature,
            "plan": plan.name,
            "used": used,
            "limit": limit,
            "upgrade_to": [
                name
                for name, candidate in PLANS.items()
                if name != plan.name and _uncapped(candidate, feature)
            ],
            "billing_url": "/billing",
        },
    )


async def _check(
    session: AsyncSession, user: CurrentUser, feature: Feature
) -> Entitled:
    now = datetime.now(UTC)
    billing = await resolve_billing(session, user.org_id)
    plan = plan_for(billing)

    used: int | None = None
    limit: int | None = None
    allowed = _feature_available(plan, feature)
    if allowed and feature == "create_workspace" and plan.max_workspaces is not None:
        limit = plan.max_workspaces
        used = (
            await session.execute(
                select(func.count())
                .select_from(Workspace)
                .where(Workspace.org_id == user.org_id)
            )
        ).scalar_one()
        allowed = used < limit
    elif allowed and feature == "record_trace" and plan.traces_per_period is not None:
        limit = plan.traces_per_period
        used = await get_usage(session, user.org_id, "traces", now=now)
        allowed = used < limit

    if not allowed:
        raise _payment_required(feature, plan, used=used, limit=limit)
    return Entitled(org_id=user.org_id, plan=plan, feature=feature, used=used, limit=limit)


def require_entitlement(
    feature: Feature, *, scope: Literal["workspace", "org"] = "workspace"
) -> Callable[..., Awaitable[Entitled]]:
    """THE feature gate. Workspace scope resolves tenancy first (404 wins over
    402); org scope is for routes with no workspace in their path."""
    if scope == "workspace":

        async def check_workspace(
            workspace: WorkspaceDep, user: CurrentUserDep, session: SessionDep
        ) -> Entitled:
            return await _check(session, user, feature)

        return check_workspace

    async def check_org(user: CurrentUserDep, session: SessionDep) -> Entitled:
        return await _check(session, user, feature)

    return check_org
