"""Documents endpoints: upload -> blob -> enqueue, listing, and status polling."""

import uuid
from pathlib import Path

from tests.billing_helpers import set_org_plan
from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _create_workspace(client: object, mode: str = "docs_qa") -> str:
    response = await client.post("/workspaces", json={"name": "Docs", "mode": mode})  # type: ignore[attr-defined]
    assert response.status_code == 201
    return str(response.json()["id"])


async def test_upload_poll_ready_flow(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    data = (CORPUS / "aurora_station.md").read_bytes()
    uploaded = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("aurora_station.md", data, "text/markdown")},
    )
    assert uploaded.status_code == 202
    body = uploaded.json()
    assert body["status"] == "pending"  # snapshot taken before the job ran
    assert body["kind"] == "md"
    assert rag.queue.jobs == [("ingest_document", (body["id"],))]

    polled = await client.get(f"/workspaces/{workspace_id}/documents/{body['id']}")
    assert polled.status_code == 200
    assert polled.json()["status"] == "ready"
    assert polled.json()["chunk_count"] > 0
    assert polled.json()["error"] is None


async def test_failed_ingestion_is_visible_via_polling(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    # Passes the perimeter guard (valid UTF-8 text) but has nothing to chunk,
    # so the failure surfaces at INGEST, not at the door — which is the path
    # this test exists to cover. (Invalid-UTF-8 bytes are now a 415 upfront;
    # see test_upload_abuse.)
    uploaded = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("empty.txt", b"   \n\t  ", "text/plain")},
    )
    assert uploaded.status_code == 202

    polled = await client.get(f"/workspaces/{workspace_id}/documents/{uploaded.json()['id']}")
    assert polled.json()["status"] == "failed"
    assert "extractable text" in polled.json()["error"]


async def test_upload_rejects_unsupported_extension(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert response.status_code == 415
    assert rag.queue.jobs == []


async def test_upload_rejects_empty_file(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert response.status_code == 400


async def test_upload_rejects_oversize_file(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("big.txt", b"a" * (10 * 1024 * 1024 + 1), "text/plain")},
    )
    assert response.status_code == 413
    assert rag.queue.jobs == []


async def test_listing_is_scoped_to_the_workspace(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")  # free caps at one workspace
    ws_a = await _create_workspace(client)
    ws_b = await _create_workspace(client)

    await client.post(
        f"/workspaces/{ws_a}/documents",
        files={"file": ("harbor_manual.txt", (CORPUS / "harbor_manual.txt").read_bytes())},
    )

    in_a = await client.get(f"/workspaces/{ws_a}/documents")
    in_b = await client.get(f"/workspaces/{ws_b}/documents")
    assert [d["filename"] for d in in_a.json()] == ["harbor_manual.txt"]
    assert in_b.json() == []


async def test_status_poll_404s_for_foreign_document(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.get(f"/workspaces/{workspace_id}/documents/{uuid.uuid4()}")
    assert response.status_code == 404
