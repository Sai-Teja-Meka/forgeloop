"""The self-improvement loop, end to end through the API and inline queue:
mine -> propose -> arena -> gate -> promote/reject/abort, plus artifact
browsing. The provider fake answers better under the candidate's added rule,
so a real quality delta flows through the real gate."""

import uuid
from pathlib import Path
from typing import Any

import httpx
import yaml

from app.kernel import Prompt
from app.selfharness.proposer import GROUNDING_RULE
from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _fixture_workspace(client: httpx.AsyncClient) -> str:
    """A workspace with the golden corpus ingested and 5 golden items."""
    response = await client.post("/workspaces", json={"name": "L", "mode": "docs_qa"})
    workspace_id = str(response.json()["id"])
    for name in ("aurora_station.md", "harbor_manual.txt", "orchid_catalog.csv"):
        upload = await client.post(
            f"/workspaces/{workspace_id}/documents",
            files={"file": (name, (CORPUS / name).read_bytes())},
        )
        assert upload.status_code == 202
    items = [
        {"question": "How is Aurora Station powered?", "expected_facts": ["so"], "canon": True},
        {"question": "What does the harbor manual regulate?"},
        {"question": "Which orchid blooms in winter?", "forbidden_claims": ["cactus"]},
        {"question": "Who commands Aurora Station?", "canon": True},
        {"question": "When does the harbor open?"},
    ]
    for item in items:
        created = await client.post(f"/workspaces/{workspace_id}/golden-items", json=item)
        assert created.status_code == 201
    return workspace_id


async def _downvoted_traces(
    client: httpx.AsyncClient, workspace_id: str, questions: list[str], feedback: dict[str, str]
) -> None:
    for question in questions:
        answer = await client.post(
            f"/workspaces/{workspace_id}/query", json={"question": question}
        )
        assert answer.status_code == 200
    traces = (await client.get(f"/workspaces/{workspace_id}/traces")).json()
    assert len(traces) >= len(questions)
    for trace in traces:
        posted = await client.post(f"/traces/{trace['id']}/feedback", json=feedback)
        assert posted.status_code in (200, 201)


async def _run_loop(client: httpx.AsyncClient, workspace_id: str) -> dict[str, Any]:
    started = await client.post(f"/workspaces/{workspace_id}/loop/run")
    assert started.status_code == 202
    run_id = started.json()["id"]
    # The inline queue executed synchronously; fetch the terminal state.
    finished = await client.get(f"/workspaces/{workspace_id}/loop/runs/{run_id}")
    assert finished.status_code == 200
    return dict(finished.json())


async def test_a_validated_improvement_is_promoted(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)
    # Three corrected thumbs-downs -> a wrong_answer weakness -> the proposer
    # adds the grounding rule.
    await _downvoted_traces(
        client,
        workspace_id,
        ["Is the station coal powered?", "Does the harbor close on Sundays?", "Is it a cactus?"],
        {"rating": "down", "correction": "that is wrong"},
    )

    # The candidate's system prompt carries the grounding rule; answer well
    # under it and badly without it. That is the quality delta the arena must
    # detect - and it must survive the incumbent replays' fidelity checks.
    def reply_fn(prompt: Prompt) -> str:
        return "It is so [1]." if GROUNDING_RULE in prompt.system else "I cannot say."

    rag.provider.reply_fn = reply_fn

    run = await _run_loop(client, workspace_id)
    assert run["status"] == "promoted", run.get("error")
    assert run["incumbent_version"] == 1
    assert run["promoted_version"] == 2
    verdict = run["verdict"]
    assert verdict["promote"] is True
    assert verdict["quality_significant"] is True
    assert verdict["p_value"] <= 0.05
    assert verdict["mean_delta"] > 0
    assert verdict["canon_regressions"] == []
    assert verdict["budget_latency_pass"] is True and verdict["budget_cost_pass"] is True
    assert len(run["evaluator_config_hash"]) == 64

    # The loop created and activated version 2, attributed to itself.
    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 2
    assert active["created_by"] == "loop"
    assert GROUNDING_RULE in active["harness"]["prompt"]["answer_rules"]

    # Artifacts: weakness report with snapshotted exemplars, promoted proposal.
    [report] = [
        r
        for r in (await client.get(f"/workspaces/{workspace_id}/weakness-reports")).json()
        if r["kind"] == "wrong_answer"
    ]
    assert report["harness_version"] == 1
    assert len(report["exemplars"]) == 3
    for exemplar in report["exemplars"]:
        assert exemplar["query_text"]  # snapshot, not a trace reference
        assert exemplar["correction"] == "that is wrong"
        assert len(exemplar["prompt_hash"]) == 64
    [proposal] = (await client.get(f"/workspaces/{workspace_id}/proposals")).json()
    assert proposal["status"] == "promoted"
    assert proposal["base_version"] == 1
    assert [c["key"] for c in proposal["changes"]] == ["prompt.answer_rules"]
    candidate = yaml.safe_load(proposal["candidate_yaml"])
    assert GROUNDING_RULE in candidate["prompt"]["answer_rules"]


async def test_no_quality_delta_is_rejected_and_nothing_activates(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)
    # Missed-source downvotes -> retrieval_miss -> top_k widening. The fake
    # provider answers identically either way: no delta, no promotion.
    await _downvoted_traces(
        client,
        workspace_id,
        ["Where is the dock ledger kept?", "Who audits the orchid catalog?"],
        {"rating": "down", "missed_source": "the appendix"},
    )

    run = await _run_loop(client, workspace_id)
    assert run["status"] == "rejected"
    assert run["promoted_version"] is None
    assert run["verdict"]["quality_significant"] is False

    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 1  # the pointer never moved
    [proposal] = (await client.get(f"/workspaces/{workspace_id}/proposals")).json()
    assert proposal["status"] == "rejected"
    assert [c["key"] for c in proposal["changes"]] == ["retrieval.top_k"]


async def test_a_corpus_change_after_tracing_aborts_on_fidelity(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)
    question = "Where exactly is the western dock ledger stored?"
    await _downvoted_traces(
        client, workspace_id, [question], {"rating": "down", "missed_source": "the ledger"}
    )
    # The corpus moves under the loop's feet: this document's only chunk is the
    # exemplar question verbatim, so the deterministic fake embedder scores it
    # cosine 1.0 and it MUST enter the replayed prompt - which the trace never saw.
    hijack = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("hijack.txt", question.encode())},
    )
    assert hijack.status_code == 202

    run = await _run_loop(client, workspace_id)
    assert run["status"] == "aborted"
    assert "prompt hash" in run["error"]
    assert run["verdict"] is None  # no partial verdict survives an abort
    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 1


async def test_a_quiet_workspace_mines_no_weakness(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "quiet", "mode": "docs_qa"})
    workspace_id = response.json()["id"]
    run = await _run_loop(client, workspace_id)
    assert run["status"] == "no_weakness"
    assert (await client.get(f"/workspaces/{workspace_id}/weakness-reports")).json() == []


async def test_a_second_concurrent_run_is_409(rag: RagFakes, make_client: ClientFactory) -> None:
    from app.db import get_sessionmaker
    from app.models import LoopRun

    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "busy", "mode": "docs_qa"})
    workspace_id = response.json()["id"]
    async with get_sessionmaker()() as session:
        session.add(LoopRun(workspace_id=uuid.UUID(workspace_id), status="running"))
        await session.commit()
    conflict = await client.post(f"/workspaces/{workspace_id}/loop/run")
    assert conflict.status_code == 409


async def test_runs_list_newest_first_and_foreign_runs_404(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "list", "mode": "docs_qa"})
    workspace_id = response.json()["id"]
    first = await _run_loop(client, workspace_id)
    second = await _run_loop(client, workspace_id)
    listed = (await client.get(f"/workspaces/{workspace_id}/loop/runs")).json()
    assert [r["id"] for r in listed] == [second["id"], first["id"]]

    ghost = await client.get(f"/workspaces/{workspace_id}/loop/runs/{uuid.uuid4()}")
    assert ghost.status_code == 404
