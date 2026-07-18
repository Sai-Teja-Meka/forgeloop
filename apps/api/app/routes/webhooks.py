"""Stripe webhooks: the ONLY writer of the org_billing entitlements table.

Signature verification is non-negotiable and never fakeable — the raw body
goes through stripe.Webhook.construct_event against the configured secret
before any field is read. Handlers are idempotent upserts: Stripe may retry
or reorder deliveries.
"""

import json
from datetime import UTC, datetime
from typing import Any

import stripe
import structlog
from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionDep
from app.models import PLAN_NAMES, Organization, OrgBilling
from app.settings import get_settings

log = structlog.get_logger()

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

_STRIPE_STATUS_MAP = {
    "active": "active",
    "trialing": "active",
    "past_due": "past_due",
    "unpaid": "past_due",
    "canceled": "canceled",
    "incomplete": "past_due",
    "incomplete_expired": "canceled",
    "paused": "past_due",
}


async def _upsert_billing(session: AsyncSession, org_id: str, **fields: Any) -> None:
    # The org may not be JIT-mirrored yet if the webhook outruns the user;
    # create the shell row so the FK holds.
    await session.execute(pg_insert(Organization).values(id=org_id).on_conflict_do_nothing())
    statement = pg_insert(OrgBilling).values(org_id=org_id, **fields)
    await session.execute(
        statement.on_conflict_do_update(index_elements=[OrgBilling.org_id], set_=fields)
    )


async def _org_for_customer(session: AsyncSession, customer_id: str | None) -> str | None:
    if customer_id is None:
        return None
    return (
        await session.execute(
            select(OrgBilling.org_id).where(OrgBilling.stripe_customer_id == customer_id)
        )
    ).scalar_one_or_none()


def _plan_from(metadata: dict[str, Any], sub: dict[str, Any] | None, settings: Any) -> str | None:
    plan = metadata.get("plan")
    if plan in PLAN_NAMES:
        return str(plan)
    if sub is not None:
        price_ids = {
            item.get("price", {}).get("id")
            for item in sub.get("items", {}).get("data", [])
            if isinstance(item, dict)
        }
        if settings.stripe_price_team in price_ids:
            return "team"
        if settings.stripe_price_pro in price_ids:
            return "pro"
    return None


def _period(sub: dict[str, Any], field: str) -> datetime | None:
    value = sub.get(field)
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, tz=UTC)
    return None


async def _handle(session: AsyncSession, event: dict[str, Any]) -> bool:
    kind = event["type"]
    obj: dict[str, Any] = event["data"]["object"]
    settings = get_settings()

    if kind == "checkout.session.completed":
        metadata = obj.get("metadata") or {}
        org_id = obj.get("client_reference_id") or metadata.get("org_id")
        plan = _plan_from(metadata, None, settings)
        if not org_id or plan is None:
            log.error("stripe.checkout_missing_org_or_plan", event_id=event["id"])
            return False
        await _upsert_billing(
            session,
            str(org_id),
            plan=plan,
            status="active",
            seats=1,
            stripe_customer_id=obj.get("customer"),
            stripe_subscription_id=obj.get("subscription"),
        )
        return True

    if kind in ("customer.subscription.created", "customer.subscription.updated"):
        metadata = obj.get("metadata") or {}
        org_id = metadata.get("org_id") or await _org_for_customer(session, obj.get("customer"))
        plan = _plan_from(metadata, obj, settings)
        if not org_id or plan is None:
            log.error("stripe.subscription_unresolvable", event_id=event["id"])
            return False
        items = obj.get("items", {}).get("data", [])
        seats = int(items[0].get("quantity", 1)) if items else 1
        await _upsert_billing(
            session,
            str(org_id),
            plan=plan,
            status=_STRIPE_STATUS_MAP.get(str(obj.get("status")), "past_due"),
            seats=seats,
            stripe_customer_id=obj.get("customer"),
            stripe_subscription_id=obj.get("id"),
            current_period_start=_period(obj, "current_period_start"),
            current_period_end=_period(obj, "current_period_end"),
        )
        return True

    if kind == "customer.subscription.deleted":
        metadata = obj.get("metadata") or {}
        org_id = metadata.get("org_id") or await _org_for_customer(session, obj.get("customer"))
        if not org_id:
            log.error("stripe.subscription_delete_unresolvable", event_id=event["id"])
            return False
        # Canceled orgs fall back to free-plan behavior (plan_for handles it);
        # the row keeps its history for the portal and support.
        await _upsert_billing(
            session,
            str(org_id),
            status="canceled",
            stripe_subscription_id=None,
            current_period_start=None,
            current_period_end=None,
        )
        return True

    return False  # unhandled event types are acknowledged, not errors


@router.post("/stripe")
async def stripe_webhook(request: Request, session: SessionDep) -> dict[str, bool]:
    settings = get_settings()
    if settings.stripe_webhook_secret is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe webhooks are not configured"
        )
    signature = request.headers.get("stripe-signature")
    if signature is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="missing stripe-signature header")
    payload = await request.body()
    try:
        # construct_event VERIFIES; the handler then reads the (now trusted)
        # raw payload as plain JSON rather than through SDK object wrappers.
        # The verifier is untyped; its contract is pinned by signature tests.
        stripe.Webhook.construct_event(  # type: ignore[no-untyped-call]
            payload, signature, settings.stripe_webhook_secret
        )
    except (stripe.SignatureVerificationError, ValueError) as exc:
        log.info("stripe.webhook_rejected", reason=str(exc))
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid signature") from exc
    event: dict[str, Any] = json.loads(payload)
    handled = await _handle(session, event)
    log.info("stripe.webhook", type=event["type"], handled=handled)
    return {"received": True, "handled": handled}
