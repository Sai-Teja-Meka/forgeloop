"""The test-wall's introspection core: find routes that skip authentication.

Kept in app/ (not tests/) so the check itself is importable, unit-testable, and
reusable; tests/test_wall.py turns it into a CI gate. A route counts as
protected when `app.auth.require_user` appears anywhere in its dependency tree
(e.g. via require_workspace).
"""

from collections.abc import Iterator
from typing import NamedTuple

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.auth import require_user

# Routes that are allowed to skip USER auth. Keep this list painfully short.
# /metrics serves aggregate counters only (no tenant data) and gates itself
# with FORGELOOP_METRICS_TOKEN — exempt from the user-JWT wall, not from all
# auth. Being here also exempts it from probe coverage (it is not tenant-scoped).
EXEMPT_PATHS = frozenset({"/healthz", "/metrics"})
EXEMPT_PREFIXES = ("/webhooks",)  # webhooks authenticate via signatures, not user JWTs


class RouteInfo(NamedTuple):
    path: str
    methods: frozenset[str]
    dependant: Dependant


def iter_api_routes(app: FastAPI) -> Iterator[RouteInfo]:
    """Yield every effective API route, whether registered directly or via an
    included router (FastAPI >= 0.139 keeps the latter lazily wrapped in
    app.routes rather than flattened). Non-API routes (/docs, /openapi.json)
    are skipped.
    """
    for route in app.routes:
        if isinstance(route, APIRoute):
            yield RouteInfo(route.path, frozenset(route.methods or ()), route.dependant)
        elif hasattr(route, "effective_route_contexts"):
            for ctx in route.effective_route_contexts():
                if isinstance(ctx.original_route, APIRoute) and ctx.dependant is not None:
                    yield RouteInfo(ctx.path, frozenset(ctx.methods), ctx.dependant)


# ── Tenancy probe coverage ─────────────────────────────────────────────────
# Routes carrying {workspace_id} are auto-probed cross-tenant by
# tests/test_wall.py. Any other route slips past those probes, so it must be
# registered here, naming the hand-written test that proves its tenancy story.
# Unregistered unprobed routes fail CI; so do stale entries for routes that no
# longer exist, and entries naming tests that don't. Same doctrine as the auth
# wall: coverage by construction, not by convention.
#
# Note the asymmetry with the auth wall: webhooks skip user-JWT auth, but they
# do NOT skip probe coverage — a future webhook route must register the test
# proving its signature-auth + tenant-resolution story.
MANUAL_TENANCY_TESTS: dict[str, str] = {
    "GET /workspaces": "tests/test_workspaces.py::test_list_is_scoped_to_own_org",
    "POST /workspaces": "tests/test_workspaces.py::test_list_is_scoped_to_own_org",
    "POST /traces/{trace_id}/feedback": (
        "tests/test_trace_feedback_api.py::test_feedback_on_a_foreign_trace_is_404"
    ),
    # Billing acts only on the caller's own org; the test proves no bleed.
    "GET /billing": "tests/test_billing_api.py::test_billing_is_isolated_per_org",
    "GET /billing/plans": "tests/test_billing_api.py::test_billing_is_isolated_per_org",
    "POST /billing/checkout": "tests/test_billing_api.py::test_checkout_uses_the_callers_org",
    "POST /billing/portal": "tests/test_billing_api.py::test_portal_requires_a_billing_account",
    # Webhooks authenticate via Stripe signatures, not user JWTs; org
    # resolution comes from signed event payloads only.
    "POST /webhooks/stripe": "tests/test_billing_api.py::test_webhook_rejects_bad_signatures",
}


def find_unprobed_routes(app: FastAPI) -> list[str]:
    """Return "METHOD /path" for every route the wall's cross-tenant
    parametrization cannot reach (no {workspace_id} in the path). /healthz is
    exempt — it serves no tenant data.
    """
    unprobed: list[str] = []
    for route in iter_api_routes(app):
        if route.path in EXEMPT_PATHS or "{workspace_id}" in route.path:
            continue
        unprobed.extend(f"{method} {route.path}" for method in sorted(route.methods))
    return sorted(unprobed)


def _declares_auth(dependant: Dependant) -> bool:
    if dependant.call is require_user:
        return True
    return any(_declares_auth(sub) for sub in dependant.dependencies)


def find_unprotected_routes(app: FastAPI) -> list[str]:
    """Return "METHOD /path" for every non-exempt API route lacking require_user."""
    unprotected: list[str] = []
    for route in iter_api_routes(app):
        if route.path in EXEMPT_PATHS or route.path.startswith(EXEMPT_PREFIXES):
            continue
        if not _declares_auth(route.dependant):
            unprotected.extend(f"{method} {route.path}" for method in sorted(route.methods))
    return sorted(unprotected)
