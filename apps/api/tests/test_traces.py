"""The trace ledger: every query leaves a complete, replayable record —
written after the response, never in its way, and never copying document text.
"""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from freezegun import freeze_time
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Trace
from app.traces import TraceDraft, cleanup_traces, run_write_trace
from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _seeded_workspace(client: object, rag: RagFakes) -> str:
    response = await client.post("/workspaces", json={"name": "T", "mode": "docs_qa"})  # type: ignore[attr-defined]
    workspace_id = str(response.json()["id"])
    for name in ("aurora_station.md", "harbor_manual.txt"):
        upload = await client.post(  # type: ignore[attr-defined]
            f"/workspaces/{workspace_id}/documents",
            files={"file": (name, (CORPUS / name).read_bytes())},
        )
        assert upload.status_code == 202
    return workspace_id


async def _traces_for(workspace_id: str) -> list[Trace]:
    async with get_sessionmaker()() as session:
        rows = await session.execute(
            select(Trace).where(Trace.workspace_id == uuid.UUID(workspace_id))
        )
        return list(rows.scalars().all())


async def test_a_query_produces_a_complete_trace(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """Prompt-5 acceptance #1: every field of the trace is populated."""
    client = make_client(_org())
    workspace_id = await _seeded_workspace(client, rag)

    rag.provider.reply = "Power comes from the fusion loop [1]."
    response = await client.post(
        f"/workspaces/{workspace_id}/query",
        json={"question": "  What powers Aurora Station?  "},
    )
    assert response.status_code == 200
    body = response.json()

    [trace] = await _traces_for(workspace_id)
    assert trace.harness_version == 1
    assert trace.mode == "docs_qa"
    assert trace.raw_query == "  What powers Aurora Station?  "
    assert trace.rewritten_query == body["rewritten_query"]
    assert trace.answer == rag.provider.reply
    assert trace.provider == "ollama" and trace.model == "llama3.2"
    assert trace.prompt_hash and set(trace.prompt_hash) <= set("0123456789abcdef")
    assert len(trace.prompt_hash) == 64
    assert trace.tokens_in > 0 and trace.tokens_out > 0
    assert trace.cost_usd >= 0.0 and trace.latency_ms >= 0
    assert trace.created_at is not None

    # Retrieval by reference: ids + scores matching the response's chunks.
    assert trace.retrieved, "retrieved must not be empty"
    assert {r["chunk_id"] for r in trace.retrieved} == {
        c["chunk_id"] for c in body["chunks"]
    }
    assert all(isinstance(r["score"], float) for r in trace.retrieved)
    [citation] = body["citations"]
    assert trace.citations == [
        {"marker": 1, "chunk_id": citation["chunk_id"], "claim": citation["claim"]}
    ]


async def test_traces_reference_chunks_but_never_copy_document_text(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """PII guardrail: no retrieved chunk text may appear anywhere in the
    trace's stored jsonb — ids and scores only."""
    client = make_client(_org())
    workspace_id = await _seeded_workspace(client, rag)
    response = await client.post(
        f"/workspaces/{workspace_id}/query", json={"question": "berthing rules?"}
    )
    chunk_texts = [c["text"] for c in response.json()["chunks"]]
    assert chunk_texts

    [trace] = await _traces_for(workspace_id)
    stored = repr(trace.retrieved) + repr(trace.citations)
    for text in chunk_texts:
        assert text not in stored


async def test_poisoned_queue_never_breaks_the_answer(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """Prompt-5 acceptance #2: killing the trace writer mid-request must not
    affect the user response — the failure only logs loudly."""

    class PoisonedQueue:
        async def enqueue(self, job: str, *args: str) -> None:
            raise RuntimeError("redis is on fire")

    client = make_client(_org())
    workspace_id = await _seeded_workspace(client, rag)

    # Poison the queue AFTER ingestion so only trace writing is affected.
    rag.queue.enqueue = PoisonedQueue().enqueue  # type: ignore[method-assign]

    response = await client.post(
        f"/workspaces/{workspace_id}/query", json={"question": "anything?"}
    )
    assert response.status_code == 200
    assert response.json()["answer"] == rag.provider.reply
    assert await _traces_for(workspace_id) == []  # trace lost, answer intact


async def _insert_trace(workspace_id: str, created_at: datetime) -> uuid.UUID:
    """A minimal trace row with an explicit age, for retention tests."""
    async with get_sessionmaker()() as session:
        draft = TraceDraft(
            workspace_id=uuid.UUID(workspace_id),
            harness_version=1,
            mode="docs_qa",
            raw_query="q",
            rewritten_query="q",
            retrieved=(),
            prompt_hash="a" * 64,
            answer="a",
            citations=(),
            provider="ollama",
            model="llama3.2",
            tokens_in=1,
            tokens_out=1,
            cost_usd=0.0,
            latency_ms=1,
        )
        trace_id = await run_write_trace(draft, session)
        trace = (
            await session.execute(select(Trace).where(Trace.id == trace_id))
        ).scalar_one()
        trace.created_at = created_at
        await session.commit()
        return trace_id


async def test_retention_cleanup_deletes_only_expired_traces(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "R", "mode": "docs_qa"})
    workspace_id = str(response.json()["id"])

    frozen_now = datetime(2027, 3, 1, 12, 0, 0, tzinfo=UTC)
    ttl = 90  # default FORGELOOP_TRACE_TTL_DAYS
    stale_a = await _insert_trace(workspace_id, frozen_now - timedelta(days=ttl + 30))
    stale_b = await _insert_trace(workspace_id, frozen_now - timedelta(days=ttl + 1))
    fresh = await _insert_trace(workspace_id, frozen_now - timedelta(days=ttl - 1))

    with freeze_time(frozen_now):
        outcome = await cleanup_traces({})
    # The sweep is global and the dev DB is shared, so other workspaces may
    # contribute deletions — assert at least ours, then scope to ours.
    assert int(outcome.removeprefix("deleted ")) >= 2

    remaining = {t.id for t in await _traces_for(workspace_id)}
    assert remaining == {fresh}
    assert stale_a not in remaining and stale_b not in remaining
