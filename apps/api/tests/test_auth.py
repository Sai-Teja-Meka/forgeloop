"""Identity resolution: Clerk JWT verification, the dev bypass, and JIT provisioning."""

import time
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

import app.auth as auth_module
from app.auth import _user_from_claims
from app.db import get_sessionmaker
from app.main import create_app
from app.models import Membership, Organization, User
from app.settings import Settings, get_settings
from tests.conftest import ClientFactory

ISSUER = "https://test-instance.clerk.local"


@pytest.fixture(scope="module")
def rsa_key() -> RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
async def jwt_client(
    monkeypatch: pytest.MonkeyPatch, rsa_key: RSAPrivateKey
) -> AsyncIterator[httpx.AsyncClient]:
    """Client against an app doing REAL JWT verification, with a stubbed JWKS fetch."""
    monkeypatch.delenv("FORGELOOP_DEV_AUTH_BYPASS", raising=False)
    monkeypatch.setenv("FORGELOOP_CLERK_ISSUER", ISSUER)
    get_settings.cache_clear()
    monkeypatch.setattr(
        auth_module,
        "_jwks_client",
        lambda url: SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=rsa_key.public_key())
        ),
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    )
    yield client
    await client.aclose()
    get_settings.cache_clear()


@pytest.fixture
async def no_auth_app_client(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.delenv("FORGELOOP_DEV_AUTH_BYPASS", raising=False)
    monkeypatch.delenv("FORGELOOP_CLERK_ISSUER", raising=False)
    get_settings.cache_clear()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    )
    yield client
    await client.aclose()
    get_settings.cache_clear()


def _token(key: RSAPrivateKey, **overrides: Any) -> str:
    claims: dict[str, Any] = {
        "sub": f"user_{uuid.uuid4().hex[:12]}",
        "org_id": f"org_{uuid.uuid4().hex[:12]}",
        "org_role": "org:admin",
        "iss": ISSUER,
        "iat": int(time.time()),
        "exp": int(time.time()) + 60,
    }
    claims.update(overrides)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


# --- JWT path -------------------------------------------------------------


async def test_valid_token_is_accepted(
    jwt_client: httpx.AsyncClient, rsa_key: RSAPrivateKey
) -> None:
    response = await jwt_client.get(
        "/workspaces", headers={"Authorization": f"Bearer {_token(rsa_key)}"}
    )
    assert response.status_code == 200


async def test_missing_token_is_401(jwt_client: httpx.AsyncClient) -> None:
    response = await jwt_client.get("/workspaces")
    assert response.status_code == 401


async def test_expired_token_is_401(jwt_client: httpx.AsyncClient, rsa_key: RSAPrivateKey) -> None:
    token = _token(rsa_key, exp=int(time.time()) - 60)
    response = await jwt_client.get("/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_wrong_issuer_is_401(jwt_client: httpx.AsyncClient, rsa_key: RSAPrivateKey) -> None:
    token = _token(rsa_key, iss="https://evil.example.com")
    response = await jwt_client.get("/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_token_without_org_is_401(
    jwt_client: httpx.AsyncClient, rsa_key: RSAPrivateKey
) -> None:
    token = _token(rsa_key, org_id=None, org_role=None)
    response = await jwt_client.get("/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_garbage_token_is_401(jwt_client: httpx.AsyncClient) -> None:
    response = await jwt_client.get(
        "/workspaces", headers={"Authorization": "Bearer not-a-jwt-at-all"}
    )
    assert response.status_code == 401


async def test_unconfigured_auth_is_401_not_500(no_auth_app_client: httpx.AsyncClient) -> None:
    """No bypass and no Clerk issuer: requests are refused, the app does not crash."""
    response = await no_auth_app_client.get(
        "/workspaces", headers={"Authorization": "Bearer whatever"}
    )
    assert response.status_code == 401


# --- claim-shape mapping ---------------------------------------------------


def test_v1_claims_map_to_current_user() -> None:
    user = _user_from_claims({"sub": "user_1", "org_id": "org_1", "org_role": "org:admin"})
    assert (user.user_id, user.org_id, user.role) == ("user_1", "org_1", "admin")


def test_v2_claims_map_to_current_user() -> None:
    user = _user_from_claims({"sub": "user_2", "o": {"id": "org_2", "rol": "member"}})
    assert (user.user_id, user.org_id, user.role) == ("user_2", "org_2", "member")


def test_unknown_role_gets_least_privilege() -> None:
    user = _user_from_claims({"sub": "user_3", "org_id": "org_3", "org_role": "org:superstar"})
    assert user.role == "member"


def test_claims_without_org_raise_401() -> None:
    with pytest.raises(HTTPException) as excinfo:
        _user_from_claims({"sub": "user_4"})
    assert excinfo.value.status_code == 401


# --- dev bypass ------------------------------------------------------------


async def test_bypass_defaults_to_dev_identity(make_client: ClientFactory) -> None:
    client = make_client(f"org_{uuid.uuid4().hex[:12]}")
    response = await client.get("/workspaces")
    assert response.status_code == 200


async def test_bypass_rejects_invalid_role_header(make_client: ClientFactory) -> None:
    client = make_client(f"org_{uuid.uuid4().hex[:12]}", role="superuser")
    response = await client.get("/workspaces")
    assert response.status_code == 400


def test_bypass_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FORGELOOP_DEV_AUTH_BYPASS", raising=False)
    assert Settings().dev_auth_bypass is False


def test_bypass_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="production"):
        Settings(env="production", dev_auth_bypass=True)


# --- JIT provisioning ------------------------------------------------------


async def test_authenticated_request_provisions_identity_rows(
    make_client: ClientFactory,
) -> None:
    org_id = f"org_{uuid.uuid4().hex[:12]}"
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    client = make_client(org_id, user_id=user_id, role="admin")

    response = await client.get("/workspaces")
    assert response.status_code == 200

    async with get_sessionmaker()() as session:
        org = await session.get(Organization, org_id)
        user = await session.get(User, user_id)
        membership = (
            await session.execute(
                select(Membership).where(
                    Membership.org_id == org_id, Membership.user_id == user_id
                )
            )
        ).scalar_one()
    assert org is not None
    assert user is not None
    assert membership.role == "admin"
