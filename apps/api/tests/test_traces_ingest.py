"""POST /traces/ingest: external traces enter the ledger as first-class rows,
metered like our own — but the miner leaves them alone (for now)."""

import uuid

import httpx

from tests.billing_helpers import set_org_plan
from tests.conftest import ClientFactory, RagFakes


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _workspace(client: httpx.AsyncClient) -> str:
    response = await client.post("/workspaces", json={"name": "I", "mode": "docs_qa"})
    assert response.status_code == 201
    return str(response.json()["id"])


async def test_an_external_trace_is_stored_and_browsable(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    chunk_id = str(uuid.uuid4())
    created = await client.post(
        f"/workspaces/{workspace_id}/traces/ingest",
        json={
            "query": "What did the agent decide?",
            "answer": "It escalated to a human [1].",
            "prompt_hash": "ab" * 32,
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "tokens_in": 900,
            "tokens_out": 120,
            "cost_usd": 0.004,
            "latency_ms": 2100,
            "retrieved": [{"chunk_id": chunk_id, "score": 0.83}],
            "citations": [{"marker": 1, "chunk_id": chunk_id, "claim": "escalated"}],
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["source"] == "external"
    assert body["harness_version"] == 1

    [trace] = (await client.get(f"/workspaces/{workspace_id}/traces")).json()
    assert trace["mode"] == "external"
    assert trace["raw_query"] == "What did the agent decide?"
    detail = (
        await client.get(f"/workspaces/{workspace_id}/traces/{body['id']}")
    ).json()
    assert detail["prompt_hash"] == "ab" * 32
    assert detail["citations"] == [{"marker": 1, "chunk_id": chunk_id, "claim": "escalated"}]

    # Metering counts external traces exactly like pipeline ones.
    assert (await client.get("/billing")).json()["usage"]["traces"]["used"] == 1


async def test_the_prompt_hash_is_derived_when_absent(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    created = await client.post(
        f"/workspaces/{workspace_id}/traces/ingest",
        json={"query": "minimal?", "answer": "minimal."},
    )
    assert created.status_code == 201
    detail = (
        await client.get(f"/workspaces/{workspace_id}/traces/{created.json()['id']}")
    ).json()
    assert len(detail["prompt_hash"]) == 64


async def test_malformed_external_traces_are_422(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _workspace(client)
    for payload in (
        {"answer": "no question"},
        {"query": "no answer?"},
        {"query": "bad hash?", "answer": "x", "prompt_hash": "not-hex"},
        {"query": "x" * 3000, "answer": "too long"},
    ):
        response = await client.post(
            f"/workspaces/{workspace_id}/traces/ingest", json=payload
        )
        assert response.status_code == 422, payload


async def test_a_downvoted_external_trace_is_mined_as_fuel_but_never_replayed(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """The doctrine, end to end: external traces are MINABLE (clusterable text
    + feedback -> a weakness report) but never REPLAYABLE (the shadow-sampler
    leaves them out of the arena, which therefore neither aborts on their
    foreign prompt hash nor counts them as evidence)."""
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
    workspace_id = await _workspace(client)
    golden = await client.post(
        f"/workspaces/{workspace_id}/golden-items", json={"question": "How is it powered?"}
    )
    assert golden.status_code == 201

    created = await client.post(
        f"/workspaces/{workspace_id}/traces/ingest",
        json={"query": "external weak?", "answer": "wrong external answer"},
    )
    trace_id = created.json()["id"]
    down = await client.post(
        f"/traces/{trace_id}/feedback", json={"rating": "down", "correction": "nope"}
    )
    assert down.status_code in (200, 201)

    started = await client.post(f"/workspaces/{workspace_id}/loop/run")
    assert started.status_code == 202
    run = (
        await client.get(f"/workspaces/{workspace_id}/loop/runs/{started.json()['id']}")
    ).json()

    # FUEL: the external down-vote MUST yield a mined weakness...
    [report] = (await client.get(f"/workspaces/{workspace_id}/weakness-reports")).json()
    assert report["kind"] == "wrong_answer"
    [exemplar] = report["exemplars"]
    assert exemplar["query_text"] == "external weak?"
    assert exemplar["source"] == "external"

    # ...but NEVER EVIDENCE: the arena ran on the golden item alone (n=1, so
    # the gate rejects for sample size) and never touched the foreign prompt -
    # no fidelity abort, no external replay in the verdict.
    assert run["status"] == "rejected", run.get("error")
    assert run["verdict"]["item_count"] == 1