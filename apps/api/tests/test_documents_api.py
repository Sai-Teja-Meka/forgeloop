"""Documents endpoints: upload -> blob -> enqueue, listing, and status polling."""

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI

from app.deps import get_blob_store, get_embedder, get_enqueuer
from tests.conftest import ClientFactory
from tests.fakes import FakeBlobStore, FakeEmbedder, InlineEnqueuer

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def rag(bypass_app: FastAPI) -> InlineEnqueuer:
    """Hermetic RAG deps: fake blob store + inline (same-loop) ingest jobs."""
    blob = FakeBlobStore()
    embedder = FakeEmbedder()
    queue = InlineEnqueuer(blob, embedder)
    bypass_app.dependency_overrides[get_blob_store] = lambda: blob
    bypass_app.dependency_overrides[get_embedder] = lambda: embedder
    bypass_app.dependency_overrides[get_enqueuer] = lambda: queue
    return queue


async def _create_workspace(client: object, mode: str = "docs_qa") -> str:
    response = await client.post("/workspaces", json={"name": "Docs", "mode": mode})  # type: ignore[attr-defined]
    assert response.status_code == 201
    return str(response.json()["id"])


async def test_upload_poll_ready_flow(rag: InlineEnqueuer, make_client: ClientFactory) -> None:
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
    assert rag.jobs == [("ingest_document", (body["id"],))]

    polled = await client.get(f"/workspaces/{workspace_id}/documents/{body['id']}")
    assert polled.status_code == 200
    assert polled.json()["status"] == "ready"
    assert polled.json()["chunk_count"] > 0
    assert polled.json()["error"] is None


async def test_failed_ingestion_is_visible_via_polling(
    rag: InlineEnqueuer, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    uploaded = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("broken.txt", b"\xff\xfe not utf8", "text/plain")},
    )
    assert uploaded.status_code == 202

    polled = await client.get(f"/workspaces/{workspace_id}/documents/{uploaded.json()['id']}")
    assert polled.json()["status"] == "failed"
    assert "UTF-8" in polled.json()["error"]


async def test_upload_rejects_unsupported_extension(
    rag: InlineEnqueuer, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert response.status_code == 415
    assert rag.jobs == []


async def test_upload_rejects_empty_file(rag: InlineEnqueuer, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert response.status_code == 400


async def test_upload_rejects_oversize_file(
    rag: InlineEnqueuer, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("big.txt", b"a" * (10 * 1024 * 1024 + 1), "text/plain")},
    )
    assert response.status_code == 413
    assert rag.jobs == []


async def test_listing_is_scoped_to_the_workspace(
    rag: InlineEnqueuer, make_client: ClientFactory
) -> None:
    client = make_client(_org())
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
    rag: InlineEnqueuer, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.get(f"/workspaces/{workspace_id}/documents/{uuid.uuid4()}")
    assert response.status_code == 404
