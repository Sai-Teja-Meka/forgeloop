"""THE TEST-WALL.

Two layers, both generated from the live route table so they cover routes that
do not exist yet:
1. every non-exempt route must declare the auth dependency, and
2. every workspace-scoped route must 404 across tenants, indistinguishably
   from a workspace that does not exist.
"""

import uuid

import pytest

from app.main import create_app
from app.wall import find_unprotected_routes, iter_api_routes
from tests.conftest import ClientFactory

_BODY_METHODS = {"POST", "PUT", "PATCH"}


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


def test_every_route_declares_the_auth_dependency() -> None:
    unprotected = find_unprotected_routes(create_app())
    assert unprotected == [], (
        f"Unprotected routes found: {unprotected}. Every route except /healthz and "
        "/webhooks/* must depend on app.auth.require_user (directly or via "
        "require_workspace)."
    )


def test_wall_catches_a_route_that_skips_auth() -> None:
    """The wall itself must fail loudly when an unauthenticated route appears."""
    app = create_app()

    @app.get("/sneaky-unauthenticated-route")
    async def sneaky() -> dict[str, str]:  # pragma: no cover - never called
        return {"oops": "no auth"}

    assert find_unprotected_routes(app) == ["GET /sneaky-unauthenticated-route"]


def _workspace_scoped_routes() -> list[tuple[str, str]]:
    """Every (method, path) in the live route table that is workspace-scoped."""
    routes: list[tuple[str, str]] = []
    for route in iter_api_routes(create_app()):
        if "{workspace_id}" in route.path:
            routes.extend((method, route.path) for method in sorted(route.methods))
    assert routes, "expected at least one workspace-scoped route"
    return sorted(routes)


@pytest.mark.parametrize(("method", "path"), _workspace_scoped_routes())
async def test_workspace_routes_return_404_across_tenants(
    method: str, path: str, make_client: ClientFactory
) -> None:
    attacker = make_client(_org(), user_id="user_attacker")
    victim = make_client(_org(), user_id="user_victim")

    created = await victim.post("/workspaces", json={"name": "victim workspace"})
    assert created.status_code == 201
    workspace_id = created.json()["id"]

    body: dict[str, str] | None = {} if method in _BODY_METHODS else None

    # Cross-tenant probe must 404...
    cross_tenant = await attacker.request(
        method, path.replace("{workspace_id}", workspace_id), json=body
    )
    assert cross_tenant.status_code == 404

    # ...and be byte-identical to probing a workspace that does not exist,
    # so existence is never leaked across tenants.
    nonexistent = await attacker.request(
        method, path.replace("{workspace_id}", str(uuid.uuid4())), json=body
    )
    assert nonexistent.status_code == 404
    assert cross_tenant.json() == nonexistent.json()

    # Sanity: the same request from the owning org is NOT a 404, proving the
    # 404 above came from tenancy, not from a broken route.
    own_org = await victim.request(
        method, path.replace("{workspace_id}", workspace_id), json=body
    )
    assert own_org.status_code != 404
