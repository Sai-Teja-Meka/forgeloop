"""THE TEST-WALL.

Three layers, all generated from the live route table so they cover routes
that do not exist yet:
1. every non-exempt route must declare the auth dependency,
2. every workspace-scoped route must 404 across tenants, indistinguishably
   from a workspace that does not exist, and
3. every route the cross-tenant probes cannot reach (no {workspace_id} in the
   path) must be registered in app.wall.MANUAL_TENANCY_TESTS, naming a real,
   hand-written tenancy test. Unregistered unprobed routes fail CI.
"""

import importlib
import uuid

import pytest

from app.main import create_app
from app.wall import (
    MANUAL_TENANCY_TESTS,
    find_unprobed_routes,
    find_unprotected_routes,
    iter_api_routes,
)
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


def test_every_route_is_probed_or_registered() -> None:
    """Probe coverage: a route either faces the auto-probes ({workspace_id} in
    its path) or names its manual tenancy test in the registry. Both gaps and
    stale registry entries fail.
    """
    unprobed = set(find_unprobed_routes(create_app()))
    unregistered = sorted(unprobed - set(MANUAL_TENANCY_TESTS))
    stale = sorted(set(MANUAL_TENANCY_TESTS) - unprobed)
    assert unregistered == [], (
        f"Routes invisible to the wall's cross-tenant probes: {unregistered}. "
        "Put {workspace_id} in the path so the wall auto-probes it, or write a "
        "tenancy test by hand and register it in app.wall.MANUAL_TENANCY_TESTS."
    )
    assert stale == [], (
        f"Stale MANUAL_TENANCY_TESTS entries (route gone or now auto-probed): {stale}."
    )


def test_every_registered_tenancy_test_exists() -> None:
    """A registry entry naming a test that was deleted or renamed is a lie."""
    for route, node_id in MANUAL_TENANCY_TESTS.items():
        file_path, _, test_name = node_id.partition("::")
        module = importlib.import_module(file_path.removesuffix(".py").replace("/", "."))
        assert callable(getattr(module, test_name, None)), (
            f"{route} is registered against {node_id}, which does not exist."
        )


def test_wall_catches_a_route_the_probes_cannot_reach() -> None:
    """The coverage check itself must flag an unprobed, unregistered route."""
    app = create_app()

    @app.post("/sneaky-unprobed-route")
    async def sneaky() -> dict[str, str]:  # pragma: no cover - never called
        return {"oops": "no workspace_id, no registry entry"}

    assert "POST /sneaky-unprobed-route" in find_unprobed_routes(app)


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
    own_org = await victim.request(method, path.replace("{workspace_id}", workspace_id), json=body)
    assert own_org.status_code != 404
