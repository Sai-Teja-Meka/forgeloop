"""Workspace CRUD, always org-scoped."""

import uuid

from tests.billing_helpers import set_org_plan
from tests.conftest import ClientFactory


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def test_create_and_get_workspace(make_client: ClientFactory) -> None:
    org = _org()
    client = make_client(org)

    created = await client.post("/workspaces", json={"name": "Research", "mode": "docs_qa"})
    assert created.status_code == 201
    payload = created.json()
    assert payload["name"] == "Research"
    assert payload["mode"] == "docs_qa"
    assert payload["org_id"] == org

    fetched = await client.get(f"/workspaces/{payload['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == payload


async def test_list_is_scoped_to_own_org(make_client: ClientFactory) -> None:
    org_a, org_b = _org(), _org()
    a, b = make_client(org_a), make_client(org_b)
    await set_org_plan(org_a, "pro")  # free caps at one workspace

    await a.post("/workspaces", json={"name": "A-1"})
    await a.post("/workspaces", json={"name": "A-2"})
    await b.post("/workspaces", json={"name": "B-1"})

    names_a = [w["name"] for w in (await a.get("/workspaces")).json()]
    names_b = [w["name"] for w in (await b.get("/workspaces")).json()]
    assert names_a == ["A-1", "A-2"]
    assert names_b == ["B-1"]


async def test_rename_workspace(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = (await client.post("/workspaces", json={"name": "Before"})).json()["id"]

    renamed = await client.patch(f"/workspaces/{workspace_id}", json={"name": "After"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "After"

    fetched = await client.get(f"/workspaces/{workspace_id}")
    assert fetched.json()["name"] == "After"


async def test_delete_workspace(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = (await client.post("/workspaces", json={"name": "Doomed"})).json()["id"]

    deleted = await client.delete(f"/workspaces/{workspace_id}")
    assert deleted.status_code == 204

    assert (await client.get(f"/workspaces/{workspace_id}")).status_code == 404
    assert (await client.get("/workspaces")).json() == []


async def test_create_rejects_blank_name(make_client: ClientFactory) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": ""})
    assert response.status_code == 422

async def test_create_rejects_unknown_mode(make_client: ClientFactory) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "W", "mode": "no_such_mode"})
    assert response.status_code == 422
    assert "unknown mode" in response.text
