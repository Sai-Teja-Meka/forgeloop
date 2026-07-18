"""Workspace API keys: hashed at rest, prefix-identifiable, revocable, and
scoped hard — one workspace, two routes, nothing else."""

import uuid

import httpx
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import ApiKey
from tests.billing_helpers import set_org_plan
from tests.conftest import ClientFactory, RagFakes


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _workspace(client: httpx.AsyncClient, name: str = "K") -> str:
    response = await client.post("/workspaces", json={"name": name, "mode": "docs_qa"})
    assert response.status_code == 201
    return str(response.json()["id"])


async def _key(client: httpx.AsyncClient, workspace_id: str) -> dict[str, str]:
    created = await client.post(
        f"/workspaces/{workspace_id}/api-keys", json={"name": "ci bot"}
    )
    assert created.status_code == 201
    return dict(created.json())


async def test_the_secret_is_shown_once_and_hashed_at_rest(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    created = await _key(client, workspace_id)
    assert created["key"].startswith("flk_") and len(created["key"]) == 44
    assert created["prefix"] == created["key"][:12]

    [listed] = (await client.get(f"/workspaces/{workspace_id}/api-keys")).json()
    assert "key" not in listed  # never again
    assert listed["prefix"] == created["prefix"]

    async with get_sessionmaker()() as session:
        row = (
            await session.execute(select(ApiKey).where(ApiKey.id == uuid.UUID(created["id"])))
        ).scalar_one()
        assert row.key_hash != created["key"]
        assert len(row.key_hash) == 64 and created["key"] not in row.key_hash


async def test_key_auth_works_on_query_and_ingest_only(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    key = (await _key(client, workspace_id))["key"]
    keyed = {"X-Api-Key": key}

    query = await client.post(
        f"/workspaces/{workspace_id}/query", json={"question": "via key?"}, headers=keyed
    )
    assert query.status_code == 200

    ingest = await client.post(
        f"/workspaces/{workspace_id}/traces/ingest",
        json={"query": "agent step?", "answer": "agent answer"},
        headers=keyed,
    )
    assert ingest.status_code == 201

    # Bearer position works too — the flk_ prefix identifies it.
    bearer = await client.post(
        f"/workspaces/{workspace_id}/query",
        json={"question": "bearer?"},
        headers={"Authorization": f"Bearer {key}", "X-Dev-Org-Id": "ignored"},
    )
    assert bearer.status_code == 200

    # Any other route is off-limits to a key, no matter how valid it is.
    for method, path in (
        ("GET", f"/workspaces/{workspace_id}/harness"),
        ("GET", f"/workspaces/{workspace_id}/api-keys"),
        ("POST", f"/workspaces/{workspace_id}/loop/run"),
        ("GET", "/billing"),
    ):
        response = await client.request(method, path, headers=keyed)
        assert response.status_code == 401, path


async def test_a_key_is_pinned_to_its_workspace(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")  # two workspaces in one org
    workspace_a = await _workspace(client, "A")
    workspace_b = await _workspace(client, "B")
    key = (await _key(client, workspace_a))["key"]

    crossed = await client.post(
        f"/workspaces/{workspace_b}/query",
        json={"question": "cross?"},
        headers={"X-Api-Key": key},
    )
    assert crossed.status_code == 404  # same org, wrong workspace: not there


async def test_revoked_and_bogus_keys_fail(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    created = await _key(client, workspace_id)

    revoke = await client.delete(
        f"/workspaces/{workspace_id}/api-keys/{created['id']}"
    )
    assert revoke.status_code == 204
    [listed] = (await client.get(f"/workspaces/{workspace_id}/api-keys")).json()
    assert listed["revoked_at"] is not None

    revoked = await client.post(
        f"/workspaces/{workspace_id}/query",
        json={"question": "still?"},
        headers={"X-Api-Key": created["key"]},
    )
    assert revoked.status_code == 401

    # Right prefix, wrong secret: constant-time compare says no.
    forged = created["key"][:12] + "0" * 32
    assert (
        await client.post(
            f"/workspaces/{workspace_id}/query",
            json={"question": "forged?"},
            headers={"X-Api-Key": forged},
        )
    ).status_code == 401

    assert (
        await client.post(
            f"/workspaces/{workspace_id}/query",
            json={"question": "junk?"},
            headers={"X-Api-Key": "flk_deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"},
        )
    ).status_code == 401
