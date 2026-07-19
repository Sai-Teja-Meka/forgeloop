"""Authorization property gauntlet.

test_wall.py already proves every workspace-scoped route 404s cross-tenant
with a byte-identical body. This suite adds the adversarial dimensions:
- a hypothesis property that the 402 entitlement payload is well-formed for
  every feature/plan and NEVER carries a tenant identifier (zero leakage);
- a canary-leak probe across every workspace-scoped route (a victim secret
  must never surface in any cross-tenant response);
- rider 3's new surfaces: API-key auth (foreign-org, revoked), and the
  ordering guarantee that tenancy 404 always precedes an entitlement 402,
  plus the 429 Retry-After contract.

Marked `tribulation`.
"""

import json
import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.billing.entitlements import _payment_required
from app.billing.plans import PLANS, RateLimit
from tests.conftest import ClientFactory, RagFakes
from tests.test_wall import _workspace_scoped_routes

pytestmark = pytest.mark.tribulation

_BODY_METHODS = {"POST", "PUT", "PATCH"}
_FEATURES = ["create_workspace", "record_trace", "on_demand_loop", "review_proposals"]


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


# ── hypothesis: the 402 payload leaks nothing and is always well-formed ──────


@given(
    feature=st.sampled_from(_FEATURES),
    plan_name=st.sampled_from(["free", "pro", "team"]),
    used=st.integers(min_value=0, max_value=1_000_000) | st.none(),
    limit=st.integers(min_value=0, max_value=1_000_000) | st.none(),
)
def test_402_payload_is_wellformed_and_carries_no_identifiers(
    feature: str, plan_name: str, used: int | None, limit: int | None
) -> None:
    exc = _payment_required(feature, PLANS[plan_name], used=used, limit=limit)  # type: ignore[arg-type,index]
    assert exc.status_code == 402
    detail = exc.detail
    assert isinstance(detail, dict)
    assert detail["error"] == "entitlement_required"
    assert detail["feature"] == feature
    assert detail["plan"] == plan_name
    assert plan_name not in detail["upgrade_to"]  # never "upgrade" to yourself
    assert detail["billing_url"] == "/billing"
    # Zero leakage: the upgrade hint carries plan names only, no tenant ids.
    blob = json.dumps(detail)
    assert "org_" not in blob and "user_" not in blob and "apikey" not in blob


# ── canary-leak probe across every workspace-scoped route ────────────────────


@pytest.mark.parametrize(("method", "path"), _workspace_scoped_routes())
async def test_no_route_leaks_a_victims_canary_cross_tenant(
    method: str, path: str, rag: RagFakes, make_client: ClientFactory
) -> None:
    canary = f"CANARY-{uuid.uuid4().hex}"
    victim = make_client(_org(), user_id="user_victim")
    attacker = make_client(_org(), user_id="user_attacker")

    workspace_id = (
        await victim.post("/workspaces", json={"name": canary, "mode": "docs_qa"})
    ).json()["id"]
    # Plant the canary in a data-returning resource too.
    await victim.post(f"/workspaces/{workspace_id}/golden-items", json={"question": canary})

    body: dict[str, str] | None = {} if method in _BODY_METHODS else None
    response = await attacker.request(
        method, path.replace("{workspace_id}", workspace_id), json=body
    )
    # Cross-tenant: never 200, never 403 (leaks existence), never a 5xx.
    assert response.status_code not in (200, 403)
    assert response.status_code < 500
    assert canary not in response.text


# ── API-key authz: foreign-org and revoked ──────────────────────────────────


async def test_a_foreign_org_key_cannot_be_used(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org_a, org_b = _org(), _org()
    a, b = make_client(org_a), make_client(org_b)
    ws_a = (await a.post("/workspaces", json={"name": "A", "mode": "docs_qa"})).json()["id"]
    ws_b = (await b.post("/workspaces", json={"name": "B", "mode": "docs_qa"})).json()["id"]
    key = (await a.post(f"/workspaces/{ws_a}/api-keys", json={"name": "k"})).json()["key"]

    # A's key against B's workspace: 404, indistinguishable from absent.
    crossed = await b.post(
        f"/workspaces/{ws_b}/query", json={"question": "hi?"}, headers={"X-Api-Key": key}
    )
    assert crossed.status_code == 404


async def test_a_revoked_key_stops_working(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    ws = (await client.post("/workspaces", json={"name": "K", "mode": "docs_qa"})).json()["id"]
    created = (await client.post(f"/workspaces/{ws}/api-keys", json={"name": "k"})).json()
    keyed = {"X-Api-Key": created["key"]}
    assert (
        await client.post(f"/workspaces/{ws}/query", json={"question": "q?"}, headers=keyed)
    ).status_code == 200
    await client.delete(f"/workspaces/{ws}/api-keys/{created['id']}")
    assert (
        await client.post(f"/workspaces/{ws}/query", json={"question": "q?"}, headers=keyed)
    ).status_code == 401


# ── ordering: tenancy 404 always precedes an entitlement 402 ─────────────────


async def test_tenancy_404_precedes_entitlement_402(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """A free org over its trace cap in its OWN workspace gets 402 — but the
    same org probing a FOREIGN workspace must get 404, never 402. A 402 there
    would leak the workspace's existence."""
    free = make_client(_org())
    own = (await free.post("/workspaces", json={"name": "own", "mode": "docs_qa"})).json()["id"]

    other_org = make_client(_org())
    foreign = (
        await other_org.post("/workspaces", json={"name": "foreign", "mode": "docs_qa"})
    ).json()["id"]

    probe = await free.post(f"/workspaces/{foreign}/loop/run")
    assert probe.status_code == 404  # tenancy first — NOT 402 (on_demand_loop)

    # And the positive control: on-demand loop on its OWN workspace is the 402.
    gated = await free.post(f"/workspaces/{own}/loop/run")
    assert gated.status_code == 402
    assert gated.json()["detail"]["feature"] == "on_demand_loop"


async def test_rate_limit_429_carries_a_matching_retry_after(
    rag: RagFakes, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        PLANS,
        "free",
        PLANS["free"].model_copy(
            update={"query_rate": RateLimit(capacity=1, refill_per_second=0.05)}
        ),
    )
    client = make_client(_org())
    ws = (await client.post("/workspaces", json={"name": "R", "mode": "docs_qa"})).json()["id"]
    assert (
        await client.post(f"/workspaces/{ws}/query", json={"question": "one?"})
    ).status_code == 200
    limited = await client.post(f"/workspaces/{ws}/query", json={"question": "two?"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) == limited.json()["detail"]["retry_after_seconds"]
