"""Golden set creation paths: manual CRUD, canonize-up, regression-down drafts.

Every trace-derived item must SNAPSHOT trace content — the retention sweep may
delete the source trace at any time (CLAUDE.md field notes).
"""

import uuid
from pathlib import Path

import httpx
from sqlalchemy import delete

from app.db import get_sessionmaker
from app.models import Trace
from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _workspace(client: httpx.AsyncClient) -> str:
    response = await client.post("/workspaces", json={"name": "G", "mode": "docs_qa"})
    assert response.status_code == 201
    return str(response.json()["id"])


async def _traced_workspace(client: httpx.AsyncClient, question: str = "power?") -> tuple[str, str]:
    """A workspace with one ingested doc and one written trace; returns (ws, trace)."""
    workspace_id = await _workspace(client)
    upload = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("aurora_station.md", (CORPUS / "aurora_station.md").read_bytes())},
    )
    assert upload.status_code == 202
    answer = await client.post(f"/workspaces/{workspace_id}/query", json={"question": question})
    assert answer.status_code == 200
    listed = await client.get(f"/workspaces/{workspace_id}/traces")
    [trace] = listed.json()
    return workspace_id, str(trace["id"])


# ── manual CRUD ──────────────────────────────────────────────────────────────


async def test_manual_item_lifecycle(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)

    created = await client.post(
        f"/workspaces/{workspace_id}/golden-items",
        json={
            "question": "How is the station powered?",
            "expected_facts": ["fusion reactor"],
            "forbidden_claims": ["solar panels"],
            "canon": True,
        },
    )
    assert created.status_code == 201
    item = created.json()
    assert item["origin"] == "manual"
    assert item["status"] == "active"
    assert item["canon"] is True
    assert item["source_trace_id"] is None

    patched = await client.patch(
        f"/workspaces/{workspace_id}/golden-items/{item['id']}",
        json={"expected_facts": ["a fusion reactor on deck two"], "canon": False},
    )
    assert patched.status_code == 200
    assert patched.json()["expected_facts"] == ["a fusion reactor on deck two"]
    assert patched.json()["canon"] is False
    assert patched.json()["question"] == "How is the station powered?"  # untouched

    deleted = await client.delete(f"/workspaces/{workspace_id}/golden-items/{item['id']}")
    assert deleted.status_code == 204
    listed = await client.get(f"/workspaces/{workspace_id}/golden-items")
    assert listed.json() == []


async def test_manual_item_validation(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)

    blank = await client.post(f"/workspaces/{workspace_id}/golden-items", json={"question": ""})
    assert blank.status_code == 422

    ghost_doc = str(uuid.uuid4())
    foreign = await client.post(
        f"/workspaces/{workspace_id}/golden-items",
        json={"question": "q?", "required_citation_doc_ids": [ghost_doc]},
    )
    assert foreign.status_code == 422
    assert ghost_doc in foreign.json()["detail"]


# ── canonize (thumbs-up → active golden item) ────────────────────────────────


async def test_canonize_snapshots_the_trace(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id, trace_id = await _traced_workspace(client, "How is the station powered?")
    await client.post(f"/traces/{trace_id}/feedback", json={"rating": "up"})

    canonized = await client.post(f"/workspaces/{workspace_id}/traces/{trace_id}/canonize", json={})
    assert canonized.status_code == 201
    item = canonized.json()
    assert item["origin"] == "canonized_up"
    assert item["status"] == "active"
    assert item["canon"] is True
    assert item["question"] == "How is the station powered?"
    # Content is snapshotted, not referenced: the answer text and the cited
    # documents were copied out of the trace.
    assert item["expected_facts"] == [rag.provider.reply]
    assert item["required_citation_doc_ids"], "cited documents must be snapshotted"
    assert item["source_trace_id"] == trace_id


async def test_canonize_requires_a_thumbs_up(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id, trace_id = await _traced_workspace(client)

    unrated = await client.post(f"/workspaces/{workspace_id}/traces/{trace_id}/canonize", json={})
    assert unrated.status_code == 422

    await client.post(f"/traces/{trace_id}/feedback", json={"rating": "down"})
    downrated = await client.post(f"/workspaces/{workspace_id}/traces/{trace_id}/canonize", json={})
    assert downrated.status_code == 422


async def test_canonize_is_once_per_trace(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id, trace_id = await _traced_workspace(client)
    await client.post(f"/traces/{trace_id}/feedback", json={"rating": "up"})

    first = await client.post(
        f"/workspaces/{workspace_id}/traces/{trace_id}/canonize",
        json={"expected_facts": ["fusion"], "canon": False},
    )
    assert first.status_code == 201
    assert first.json()["expected_facts"] == ["fusion"]  # explicit facts win
    assert first.json()["canon"] is False

    second = await client.post(f"/workspaces/{workspace_id}/traces/{trace_id}/canonize", json={})
    assert second.status_code == 409


async def test_canonize_a_foreign_trace_is_404(rag: RagFakes, make_client: ClientFactory) -> None:
    victim = make_client(_org())
    attacker = make_client(_org(), user_id="user_attacker")
    _, trace_id = await _traced_workspace(victim)
    attacker_workspace = await _workspace(attacker)

    # The attacker probes THEIR workspace with the victim's trace id: the
    # trace is not in that workspace, so it must be a plain 404.
    probe = await attacker.post(
        f"/workspaces/{attacker_workspace}/traces/{trace_id}/canonize", json={}
    )
    assert probe.status_code == 404


# ── regression drafts (thumbs-down → review queue) ───────────────────────────


async def test_thumbs_down_drafts_a_regression_item(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id, trace_id = await _traced_workspace(client, "Where is the reactor?")

    await client.post(
        f"/traces/{trace_id}/feedback",
        json={"rating": "down", "correction": "It is on deck two."},
    )
    queue = await client.get(
        f"/workspaces/{workspace_id}/golden-items", params={"status": "pending_review"}
    )
    [draft] = queue.json()
    assert draft["origin"] == "regression_down"
    assert draft["question"] == "Where is the reactor?"
    assert draft["expected_facts"] == ["It is on deck two."]  # the correction
    assert draft["forbidden_claims"] == [rag.provider.reply]  # the bad answer
    assert draft["canon"] is False

    # Active set is untouched until a human confirms.
    active = await client.get(
        f"/workspaces/{workspace_id}/golden-items", params={"status": "active"}
    )
    assert active.json() == []


async def test_repeat_thumbs_down_drafts_only_once(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    alice = make_client(org, user_id="user_alice")
    bob = make_client(org, user_id="user_bob")
    workspace_id, trace_id = await _traced_workspace(alice)

    await alice.post(f"/traces/{trace_id}/feedback", json={"rating": "down"})
    await alice.post(f"/traces/{trace_id}/feedback", json={"rating": "down"})
    await bob.post(f"/traces/{trace_id}/feedback", json={"rating": "down"})

    queue = await alice.get(
        f"/workspaces/{workspace_id}/golden-items", params={"status": "pending_review"}
    )
    assert len(queue.json()) == 1


async def test_confirm_activates_a_draft_with_edits(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id, trace_id = await _traced_workspace(client)
    await client.post(f"/traces/{trace_id}/feedback", json={"rating": "down"})
    queue = await client.get(
        f"/workspaces/{workspace_id}/golden-items", params={"status": "pending_review"}
    )
    [draft] = queue.json()

    confirmed = await client.post(
        f"/workspaces/{workspace_id}/golden-items/{draft['id']}/confirm",
        json={"expected_facts": ["the fusion reactor"], "canon": True},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    assert confirmed.json()["expected_facts"] == ["the fusion reactor"]
    assert confirmed.json()["canon"] is True

    again = await client.post(
        f"/workspaces/{workspace_id}/golden-items/{draft['id']}/confirm", json={}
    )
    assert again.status_code == 409


async def test_golden_item_survives_trace_deletion(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """The retention sweep may delete the source trace; the snapshot lives on."""
    client = make_client(_org())
    workspace_id, trace_id = await _traced_workspace(client)
    await client.post(f"/traces/{trace_id}/feedback", json={"rating": "up"})
    canonized = await client.post(f"/workspaces/{workspace_id}/traces/{trace_id}/canonize", json={})
    assert canonized.status_code == 201

    async with get_sessionmaker()() as session:
        await session.execute(delete(Trace).where(Trace.id == uuid.UUID(trace_id)))
        await session.commit()

    listed = await client.get(f"/workspaces/{workspace_id}/golden-items")
    [item] = listed.json()
    assert item["source_trace_id"] is None  # breadcrumb nulled by SET NULL
    assert item["question"]  # the snapshot is intact
    assert item["expected_facts"]
