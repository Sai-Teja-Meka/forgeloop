"""Feedback upserts (one row per trace per user) and the filterable trace list.

/traces/{id}/feedback has no {workspace_id} in its path, so the tenancy wall
cannot parametrize it — the cross-tenant 404 is tested explicitly here.
"""

import uuid
from pathlib import Path

import httpx

from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _traced_workspace(client: httpx.AsyncClient, questions: list[str]) -> str:
    """A workspace with one written trace per question."""
    response = await client.post("/workspaces", json={"name": "F", "mode": "docs_qa"})
    workspace_id = str(response.json()["id"])
    upload = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("aurora_station.md", (CORPUS / "aurora_station.md").read_bytes())},
    )
    assert upload.status_code == 202
    for question in questions:
        answer = await client.post(
            f"/workspaces/{workspace_id}/query", json={"question": question}
        )
        assert answer.status_code == 200
    return workspace_id


async def _trace_ids(client: httpx.AsyncClient, workspace_id: str) -> list[str]:
    listed = await client.get(f"/workspaces/{workspace_id}/traces")
    assert listed.status_code == 200
    return [t["id"] for t in listed.json()]


async def test_feedback_upserts_one_row_per_trace_per_user(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    alice = make_client(org, user_id="user_alice")
    bob = make_client(org, user_id="user_bob")
    workspace_id = await _traced_workspace(alice, ["power?"])
    [trace_id] = await _trace_ids(alice, workspace_id)

    first = await alice.post(
        f"/traces/{trace_id}/feedback",
        json={"rating": "up", "correction": None, "missed_source": None},
    )
    assert first.status_code == 200
    assert first.json()["rating"] == "up"

    # Same user again: the row is replaced, not duplicated.
    second = await alice.post(
        f"/traces/{trace_id}/feedback",
        json={"rating": "down", "correction": "wrong reactor"},
    )
    assert second.status_code == 200
    assert second.json()["rating"] == "down"
    assert second.json()["correction"] == "wrong reactor"

    # A different user gets their own row.
    other = await bob.post(f"/traces/{trace_id}/feedback", json={"rating": "up"})
    assert other.status_code == 200

    detail = await alice.get(f"/workspaces/{workspace_id}/traces/{trace_id}")
    feedback = detail.json()["feedback"]
    assert {f["user_id"]: f["rating"] for f in feedback} == {
        "user_alice": "down",
        "user_bob": "up",
    }
    assert detail.json()["ratings"] == {"up": 1, "down": 1}


async def test_feedback_on_a_foreign_trace_is_404(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    victim = make_client(_org())
    attacker = make_client(_org(), user_id="user_attacker")
    workspace_id = await _traced_workspace(victim, ["power?"])
    [trace_id] = await _trace_ids(victim, workspace_id)

    cross_tenant = await attacker.post(
        f"/traces/{trace_id}/feedback", json={"rating": "down"}
    )
    missing = await attacker.post(
        f"/traces/{uuid.uuid4()}/feedback", json={"rating": "down"}
    )
    assert cross_tenant.status_code == missing.status_code == 404
    assert cross_tenant.json() == missing.json()


async def test_trace_list_filters(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _traced_workspace(client, ["one?", "two?", "three?"])
    trace_ids = await _trace_ids(client, workspace_id)
    assert len(trace_ids) == 3

    await client.post(f"/traces/{trace_ids[0]}/feedback", json={"rating": "down"})
    await client.post(f"/traces/{trace_ids[1]}/feedback", json={"rating": "up"})

    down_only = await client.get(
        f"/workspaces/{workspace_id}/traces", params={"rating": "down"}
    )
    assert [t["id"] for t in down_only.json()] == [trace_ids[0]]

    by_version = await client.get(
        f"/workspaces/{workspace_id}/traces", params={"harness_version": 1}
    )
    assert len(by_version.json()) == 3
    ghost_version = await client.get(
        f"/workspaces/{workspace_id}/traces", params={"harness_version": 99}
    )
    assert ghost_version.json() == []

    newest = await client.get(f"/workspaces/{workspace_id}/traces")
    stamps = [t["created_at"] for t in newest.json()]
    assert stamps == sorted(stamps, reverse=True)

    until_past = await client.get(
        f"/workspaces/{workspace_id}/traces", params={"until": "2000-01-01T00:00:00Z"}
    )
    assert until_past.json() == []

    paged = await client.get(
        f"/workspaces/{workspace_id}/traces", params={"limit": 2, "offset": 2}
    )
    assert len(paged.json()) == 1


async def test_trace_detail_exposes_the_full_pipeline_record(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _traced_workspace(client, ["power?"])
    [trace_id] = await _trace_ids(client, workspace_id)

    detail = (await client.get(f"/workspaces/{workspace_id}/traces/{trace_id}")).json()
    assert detail["raw_query"] == "power?"
    assert detail["rewritten_query"]
    assert detail["retrieved"] and {"chunk_id", "score"} <= set(detail["retrieved"][0])
    assert len(detail["prompt_hash"]) == 64
    assert detail["answer"] == rag.provider.reply
    assert detail["tokens_in"] > 0 and detail["tokens_out"] > 0
    assert detail["feedback"] == []
