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

# Routes that are allowed to skip auth. Keep this list painfully short.
EXEMPT_PATHS = frozenset({"/healthz"})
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
