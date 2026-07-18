"""Identity resolution: Clerk JWT, workspace API key, or the dev bypass -> CurrentUser.

Every route except /healthz and webhooks must depend on `require_user`, directly
or through another dependency such as `require_workspace`. The test-wall
(tests/test_wall.py, via app/wall.py) enforces this by construction.

API keys (flk_...) are a third identity class, resolved here so the wall
stays a single choke point: a key authenticates as its org, is pinned to its
workspace (tenancy re-checks the pin), and may only call the two programmatic
routes listed in API_KEY_ROUTE_NAMES.
"""

import hashlib
import hmac
from functools import lru_cache
from typing import Annotated, Any

import anyio.to_thread
import jwt
import structlog
from fastapi import Depends, HTTPException, Request, status
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionDep
from app.models import ROLES, ApiKey, Membership, Organization, Role, User
from app.settings import Settings, get_settings

log = structlog.get_logger()

_bearer = HTTPBearer(auto_error=False, description="Clerk session JWT")

DEV_USER_HEADER = "X-Dev-User-Id"
DEV_ORG_HEADER = "X-Dev-Org-Id"
DEV_ROLE_HEADER = "X-Dev-Role"

API_KEY_HEADER = "X-Api-Key"
API_KEY_TOKEN_PREFIX = "flk_"
# Endpoint function names an API key may call. Everything else 401s: a leaked
# key must never manage harnesses, golden sets, keys, or billing.
API_KEY_ROUTE_NAMES = frozenset({"query_workspace", "ingest_external_trace"})


class CurrentUser(BaseModel, frozen=True):
    user_id: str
    org_id: str
    role: Role
    email: str | None = None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@lru_cache
def _jwks_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_keys=True)


def _decode_token(token: str, settings: Settings) -> dict[str, Any]:
    """Verify signature (RS256 via Clerk JWKS), expiry, and issuer; return claims."""
    jwks_url = settings.clerk_jwks_url
    if jwks_url is None:
        raise _unauthorized("Authentication is not configured on this server")
    signing_key = _jwks_client(jwks_url).get_signing_key_from_jwt(token).key
    return jwt.decode(
        token,
        signing_key,
        algorithms=["RS256"],
        issuer=settings.clerk_issuer,
        options={"require": ["exp", "sub"]},
    )


def _normalize_role(raw: str | None) -> Role:
    """Map a Clerk org role claim (e.g. "org:admin") to a domain role.

    Unknown roles get least privilege rather than an error, so custom Clerk
    roles never lock anyone out entirely.
    """
    if raw is None:
        return "member"
    normalized = raw.removeprefix("org:")
    if normalized in ROLES:
        return normalized
    return "member"


def _user_from_claims(claims: dict[str, Any]) -> CurrentUser:
    """Build a CurrentUser from verified claims.

    Supports both Clerk session token shapes: v1 (top-level org_id/org_role)
    and v2 (an "o" object with id/rol).
    """
    org_v2 = claims.get("o")
    if isinstance(org_v2, dict):
        org_id = org_v2.get("id")
        raw_role = org_v2.get("rol")
    else:
        org_id = claims.get("org_id")
        raw_role = claims.get("org_role")
    if not isinstance(org_id, str) or not org_id:
        raise _unauthorized("Token has no active organization")
    email = claims.get("email")
    return CurrentUser(
        user_id=claims["sub"],
        org_id=org_id,
        role=_normalize_role(raw_role if isinstance(raw_role, str) else None),
        email=email if isinstance(email, str) else None,
    )


def _bypass_user(request: Request, settings: Settings) -> CurrentUser:
    """DEV_AUTH_BYPASS identity: fixed defaults, selectable via X-Dev-* headers."""
    if settings.env == "production":  # unreachable (settings refuse this), kept as a tripwire
        raise _unauthorized("Auth bypass is not available in production")
    role = request.headers.get(DEV_ROLE_HEADER, "owner")
    if role not in ROLES:
        raise HTTPException(status_code=400, detail=f"{DEV_ROLE_HEADER} must be one of {ROLES}")
    return CurrentUser(
        user_id=request.headers.get(DEV_USER_HEADER, "user_dev"),
        org_id=request.headers.get(DEV_ORG_HEADER, "org_dev"),
        role=role,
        email="dev@forgeloop.local",
    )


async def _provision(session: AsyncSession, user: CurrentUser) -> None:
    """JIT-mirror the verified identity into our tables; Clerk stays the source of truth."""
    await session.execute(
        pg_insert(Organization).values(id=user.org_id).on_conflict_do_nothing()
    )
    await session.execute(
        pg_insert(User).values(id=user.user_id, email=user.email).on_conflict_do_nothing()
    )
    membership = pg_insert(Membership).values(
        org_id=user.org_id, user_id=user.user_id, role=user.role
    )
    await session.execute(
        membership.on_conflict_do_update(
            index_elements=[Membership.org_id, Membership.user_id],
            set_={"role": user.role},
        )
    )


def _api_key_token(request: Request) -> str | None:
    """A key travels as X-Api-Key or as a Bearer token with the flk_ prefix
    (the prefix is what makes keys identifiable in either position)."""
    header = request.headers.get(API_KEY_HEADER)
    if header:
        return header
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token.startswith(API_KEY_TOKEN_PREFIX):
        return token
    return None


async def _api_key_user(request: Request, session: AsyncSession, token: str) -> CurrentUser:
    """Resolve an flk_ key: prefix lookup, constant-time hash compare, route
    allowlist, then pin the request to the key's workspace for tenancy."""
    route = request.scope.get("route")
    if not isinstance(route, APIRoute) or route.name not in API_KEY_ROUTE_NAMES:
        raise _unauthorized("API keys may only call query and trace ingest")
    prefix = token[: len(API_KEY_TOKEN_PREFIX) + 8]
    row = (
        await session.execute(select(ApiKey).where(ApiKey.prefix == prefix))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise _unauthorized("Unknown or revoked API key")
    digest = hashlib.sha256(token.encode()).hexdigest()
    if not hmac.compare_digest(digest, row.key_hash):
        raise _unauthorized("Unknown or revoked API key")
    request.state.api_key_workspace_id = row.workspace_id
    return CurrentUser(user_id=f"apikey:{row.prefix}", org_id=row.org_id, role="member")


async def require_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    """THE auth dependency. Resolves and provisions the caller or raises 401."""
    settings = get_settings()
    api_key = _api_key_token(request)
    if api_key is not None:
        # Checked before the bypass so keys behave identically in dev and prod.
        # No JIT provisioning: a key is not a person.
        return await _api_key_user(request, session, api_key)
    if settings.dev_auth_bypass:
        user = _bypass_user(request, settings)
    else:
        if credentials is None:
            raise _unauthorized("Missing bearer token")
        try:
            claims = await anyio.to_thread.run_sync(
                _decode_token, credentials.credentials, settings
            )
        except jwt.PyJWTError as exc:
            log.info("auth.token_rejected", reason=str(exc))
            raise _unauthorized("Invalid or expired token") from exc
        user = _user_from_claims(claims)
    await _provision(session, user)
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(require_user)]
