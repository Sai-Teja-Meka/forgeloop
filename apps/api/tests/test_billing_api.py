"""Billing: plans, the single entitlement gate, webhooks, and period resets.

The webhook tests deliver stripe-cli-style fixture events through the REAL
signature verifier (stripe.Webhook.construct_event) — payloads are signed
with the test webhook secret exactly as Stripe signs deliveries. Entitlement
changes are only ever observed through behavior: the same request that 402'd
before the upgrade succeeds after it.
"""

import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from freezegun import freeze_time

from app import deps
from app.billing.plans import PLANS
from app.settings import get_settings
from tests.billing_helpers import set_org_plan
from tests.conftest import ClientFactory, RagFakes

FIXTURES = Path(__file__).parent / "fixtures" / "stripe"

WEBHOOK_SECRET = "whsec_test_secret"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


def _sign(payload: bytes, secret: str = WEBHOOK_SECRET, *, timestamp: int | None = None) -> str:
    """Sign exactly the way Stripe does: t=...,v1=HMAC-SHA256(secret, t.payload)."""
    t = timestamp if timestamp is not None else int(time.time())
    digest = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={digest}"


@pytest.fixture
def stripe_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORGELOOP_STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("FORGELOOP_STRIPE_PRICE_PRO", "price_test_pro")
    monkeypatch.setenv("FORGELOOP_STRIPE_PRICE_TEAM", "price_test_team")
    get_settings.cache_clear()


def _event(fixture: str, org_id: str, **object_overrides: Any) -> bytes:
    payload = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    obj = payload["data"]["object"]
    if "client_reference_id" in obj:
        obj["client_reference_id"] = org_id
    obj.setdefault("metadata", {})["org_id"] = org_id
    obj.update(object_overrides)
    return json.dumps(payload).encode()


async def _post_event(
    client: httpx.AsyncClient, fixture: str, org_id: str, **object_overrides: Any
) -> httpx.Response:
    payload = _event(fixture, org_id, **object_overrides)
    return await client.post(
        "/webhooks/stripe", content=payload, headers={"stripe-signature": _sign(payload)}
    )


async def _workspace(client: httpx.AsyncClient) -> str:
    response = await client.post("/workspaces", json={"name": "B", "mode": "docs_qa"})
    assert response.status_code == 201
    return str(response.json()["id"])


def _cap_free_traces(monkeypatch: pytest.MonkeyPatch, cap: int) -> None:
    monkeypatch.setitem(
        PLANS, "free", PLANS["free"].model_copy(update={"traces_per_period": cap})
    )


# ── plan resolution and isolation ────────────────────────────────────────────


async def test_billing_defaults_to_free(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    await _workspace(client)  # JIT-provisions the org
    billing = (await client.get("/billing")).json()
    assert billing["plan"]["name"] == "free"
    assert billing["plan"]["traces_per_period"] == 500
    assert billing["usage"]["traces"] == {"used": 0, "limit": 500}
    assert billing["has_stripe_customer"] is False
    plans = (await client.get("/billing/plans")).json()
    assert [p["name"] for p in plans] == ["free", "pro", "team"]


async def test_billing_is_isolated_per_org(rag: RagFakes, make_client: ClientFactory) -> None:
    org_a, org_b = _org(), _org()
    a, b = make_client(org_a), make_client(org_b)
    workspace_a = await _workspace(a)
    await _workspace(b)
    answer = await a.post(f"/workspaces/{workspace_a}/query", json={"question": "hi?"})
    assert answer.status_code == 200

    assert (await a.get("/billing")).json()["usage"]["traces"]["used"] == 1
    assert (await b.get("/billing")).json()["usage"]["traces"]["used"] == 0


# ── the acceptance flow: cap -> 402 -> webhook upgrade -> lifted ─────────────


async def test_free_org_hitting_the_trace_cap_gets_a_clean_402(
    rag: RagFakes, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cap_free_traces(monkeypatch, 2)
    client = make_client(_org())
    workspace_id = await _workspace(client)
    for question in ("one?", "two?"):
        ok = await client.post(f"/workspaces/{workspace_id}/query", json={"question": question})
        assert ok.status_code == 200

    denied = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "three?"})
    assert denied.status_code == 402
    detail = denied.json()["detail"]
    assert detail == {
        "error": "entitlement_required",
        "feature": "record_trace",
        "plan": "free",
        "used": 2,
        "limit": 2,
        "upgrade_to": ["pro", "team"],
        "billing_url": "/billing",
    }
    # The ingest wedge is capped by the same single gate.
    ingest = await client.post(
        f"/workspaces/{workspace_id}/traces/ingest",
        json={"query": "external?", "answer": "external answer"},
    )
    assert ingest.status_code == 402


async def test_stripe_webhook_upgrade_lifts_the_cap(
    rag: RagFakes,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    stripe_env: None,
) -> None:
    _cap_free_traces(monkeypatch, 2)
    org = _org()
    client = make_client(org)
    workspace_id = await _workspace(client)
    for question in ("one?", "two?"):
        await client.post(f"/workspaces/{workspace_id}/query", json={"question": question})
    denied = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "three?"})
    assert denied.status_code == 402

    # The upgrade arrives exactly as Stripe delivers it: signed fixture events.
    checkout = await _post_event(client, "checkout_completed", org)
    assert checkout.status_code == 200 and checkout.json()["handled"] is True
    updated = await _post_event(client, "subscription_updated", org)
    assert updated.status_code == 200 and updated.json()["handled"] is True

    billing = (await client.get("/billing")).json()
    assert billing["plan"]["name"] == "pro"
    assert billing["usage"]["traces"]["limit"] is None
    assert billing["has_stripe_customer"] is True

    lifted = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "three?"})
    assert lifted.status_code == 200


async def test_subscription_deleted_reverts_to_free_behavior(
    rag: RagFakes,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    stripe_env: None,
) -> None:
    _cap_free_traces(monkeypatch, 1)
    org = _org()
    client = make_client(org)
    workspace_id = await _workspace(client)
    await _post_event(client, "checkout_completed", org)
    await _post_event(client, "subscription_updated", org)
    for question in ("one?", "two?"):  # pro: uncapped
        ok = await client.post(f"/workspaces/{workspace_id}/query", json={"question": question})
        assert ok.status_code == 200

    deleted = await _post_event(client, "subscription_deleted", org)
    assert deleted.status_code == 200 and deleted.json()["handled"] is True
    assert (await client.get("/billing")).json()["plan"]["name"] == "free"
    denied = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "more?"})
    assert denied.status_code == 402  # back under the free cap, already over it


async def test_webhook_rejects_bad_signatures(
    rag: RagFakes, make_client: ClientFactory, stripe_env: None
) -> None:
    client = make_client(_org())
    payload = _event("checkout_completed", _org())

    unsigned = await client.post("/webhooks/stripe", content=payload)
    assert unsigned.status_code == 400

    wrong_secret = await client.post(
        "/webhooks/stripe",
        content=payload,
        headers={"stripe-signature": _sign(payload, "whsec_wrong")},
    )
    assert wrong_secret.status_code == 400

    tampered = await client.post(
        "/webhooks/stripe",
        content=payload + b" ",
        headers={"stripe-signature": _sign(payload)},
    )
    assert tampered.status_code == 400

    stale = await client.post(
        "/webhooks/stripe",
        content=payload,
        headers={"stripe-signature": _sign(payload, timestamp=int(time.time()) - 100_000)},
    )
    assert stale.status_code == 400


# ── the fake clock: caps reset at period boundaries ──────────────────────────


async def test_caps_reset_at_the_period_boundary(
    rag: RagFakes, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _cap_free_traces(monkeypatch, 1)
    client = make_client(_org())
    # FastAPI prepares a route's response model on FIRST call; warm /billing
    # before freezing so its datetime fields aren't built from FakeDatetime.
    warmup = await client.get("/billing")
    assert warmup.status_code == 200
    with freeze_time("2026-07-31T12:00:00Z") as clock:
        workspace_id = await _workspace(client)
        ok = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "july?"})
        assert ok.status_code == 200
        denied = await client.post(
            f"/workspaces/{workspace_id}/query", json={"question": "again?"}
        )
        assert denied.status_code == 402

        # Midnight passes; a new calendar month is a new usage period.
        clock.move_to("2026-08-01T00:00:01Z")
        fresh = await client.post(
            f"/workspaces/{workspace_id}/query", json={"question": "august?"}
        )
        assert fresh.status_code == 200
        usage = (await client.get("/billing")).json()["usage"]["traces"]
        assert usage == {"used": 1, "limit": 1}  # August's counter, not July's


# ── the other gated features, all through the one dependency ─────────────────


async def test_free_orgs_get_the_weekly_loop_only(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    denied = await client.post(f"/workspaces/{workspace_id}/loop/run")
    assert denied.status_code == 402
    detail = denied.json()["detail"]
    assert detail["feature"] == "on_demand_loop"
    assert detail["upgrade_to"] == ["pro", "team"]


async def test_a_second_workspace_needs_an_upgrade(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    await _workspace(client)
    denied = await client.post("/workspaces", json={"name": "second", "mode": "docs_qa"})
    assert denied.status_code == 402
    detail = denied.json()["detail"]
    assert detail["feature"] == "create_workspace"
    assert detail["used"] == 1 and detail["limit"] == 1


async def test_the_review_workflow_is_team_only(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    workspace_id = await _workspace(client)
    await set_org_plan(org, "pro")
    denied = await client.post(
        f"/workspaces/{workspace_id}/proposals/{uuid.uuid4()}/approve"
    )
    assert denied.status_code == 402
    assert denied.json()["detail"]["upgrade_to"] == ["team"]


async def test_loop_runs_are_metered(rag: RagFakes, make_client: ClientFactory) -> None:
    org = _org()
    client = make_client(org)
    workspace_id = await _workspace(client)
    await set_org_plan(org, "pro")
    started = await client.post(f"/workspaces/{workspace_id}/loop/run")
    assert started.status_code == 202  # terminal: no_weakness (quiet workspace)
    assert (await client.get("/billing")).json()["usage"]["loop_runs"]["used"] == 1


# ── checkout and portal (fake gateway; Stripe network never touched) ─────────


class FakeStripeGateway:
    def __init__(self) -> None:
        self.checkouts: list[dict[str, Any]] = []
        self.portals: list[str] = []

    async def create_checkout_session(
        self, *, org_id: str, plan: str, customer_id: str | None
    ) -> str:
        self.checkouts.append({"org_id": org_id, "plan": plan, "customer_id": customer_id})
        return "https://checkout.stripe.test/session"

    async def create_portal_session(self, *, customer_id: str) -> str:
        self.portals.append(customer_id)
        return "https://portal.stripe.test/session"


@pytest.fixture
def stripe_gateway(rag: RagFakes, bypass_app: Any) -> FakeStripeGateway:
    fake = FakeStripeGateway()
    bypass_app.dependency_overrides[deps.get_stripe_gateway_factory] = lambda: lambda: fake
    return fake


async def test_checkout_uses_the_callers_org(
    make_client: ClientFactory, stripe_gateway: FakeStripeGateway
) -> None:
    org = _org()
    client = make_client(org)
    await _workspace(client)
    response = await client.post("/billing/checkout", json={"plan": "pro"})
    assert response.status_code == 200
    assert response.json()["url"] == "https://checkout.stripe.test/session"
    assert stripe_gateway.checkouts == [{"org_id": org, "plan": "pro", "customer_id": None}]

    already = await client.post("/billing/checkout", json={"plan": "pro"})
    assert already.status_code == 200  # still free until the webhook lands
    await set_org_plan(org, "pro")
    conflict = await client.post("/billing/checkout", json={"plan": "pro"})
    assert conflict.status_code == 409


async def test_portal_requires_a_billing_account(
    make_client: ClientFactory,
    stripe_gateway: FakeStripeGateway,
    stripe_env: None,
) -> None:
    org = _org()
    client = make_client(org)
    await _workspace(client)
    no_account = await client.post("/billing/portal")
    assert no_account.status_code == 409

    await _post_event(client, "checkout_completed", org)  # stores the customer id
    portal = await client.post("/billing/portal")
    assert portal.status_code == 200
    assert stripe_gateway.portals == ["cus_test_123"]


async def test_checkout_without_stripe_configured_is_503(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    await _workspace(client)
    response = await client.post("/billing/checkout", json={"plan": "pro"})
    assert response.status_code == 503
