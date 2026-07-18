"""The Stripe seam: a small port for the two session types routes create.

Real calls go through the stripe SDK with the configured secret key; tests
override the dependency with a fake. Webhook signature verification does NOT
live here - the webhook route verifies with stripe.Webhook.construct_event
directly, because that check must never be fakeable.
"""

from typing import Any, Protocol, cast

import anyio.to_thread
import stripe

from app.models import PlanName
from app.settings import Settings


class StripeNotConfiguredError(RuntimeError):
    """Stripe keys/prices are missing from the environment."""


class StripeGateway(Protocol):
    async def create_checkout_session(
        self, *, org_id: str, plan: PlanName, customer_id: str | None
    ) -> str:
        """Returns the hosted checkout URL."""
        ...

    async def create_portal_session(self, *, customer_id: str) -> str:
        """Returns the hosted billing-portal URL."""
        ...


class LiveStripeGateway:
    def __init__(self, settings: Settings) -> None:
        if settings.stripe_secret_key is None:
            raise StripeNotConfiguredError("FORGELOOP_STRIPE_SECRET_KEY is not set")
        self._settings = settings
        self._client = stripe.StripeClient(settings.stripe_secret_key)

    def _price_for(self, plan: PlanName) -> str:
        price = {
            "pro": self._settings.stripe_price_pro,
            "team": self._settings.stripe_price_team,
        }.get(plan)
        if price is None:
            raise StripeNotConfiguredError(f"no Stripe price configured for plan {plan!r}")
        return price

    async def create_checkout_session(
        self, *, org_id: str, plan: PlanName, customer_id: str | None
    ) -> str:
        params: dict[str, Any] = {
            "mode": "subscription",
            "line_items": [{"price": self._price_for(plan), "quantity": 1}],
            "client_reference_id": org_id,
            "metadata": {"org_id": org_id, "plan": plan},
            # Subscription events carry the org too, so webhook handlers never
            # have to guess from a customer id alone.
            "subscription_data": {"metadata": {"org_id": org_id, "plan": plan}},
            "success_url": f"{self._settings.web_base_url}/billing?checkout=success",
            "cancel_url": f"{self._settings.web_base_url}/billing?checkout=canceled",
        }
        if customer_id is not None:
            params["customer"] = customer_id
        session = await anyio.to_thread.run_sync(
            lambda: self._client.checkout.sessions.create(params=cast(Any, params))
        )
        if session.url is None:
            raise StripeNotConfiguredError("Stripe returned a checkout session without a URL")
        return session.url

    async def create_portal_session(self, *, customer_id: str) -> str:
        session = await anyio.to_thread.run_sync(
            lambda: self._client.billing_portal.sessions.create(
                params={
                    "customer": customer_id,
                    "return_url": f"{self._settings.web_base_url}/billing",
                }
            )
        )
        return session.url
