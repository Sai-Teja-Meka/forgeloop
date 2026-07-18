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
from tests.billing_helpers import set_org_plan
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


async def test_soul_a_crippled_harness_heals_itself(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """The soul test - the product's full claim in one flow: crippled harness
    -> loop run -> AUTO-promotion (knob-only, no human) -> the workspace's
    version ticks -> the eval score strictly improves."""
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
    workspace_id = await _fixture_workspace(client)
    # Grow the corpus past top_k=5 (3 fixture docs + 4 extras = 7 single-chunk
    # documents) so widening retrieval can actually change the prompt.
    extras = {
        "annex_a.txt": b"The annex vault stores the dock ledger duplicates.",
        "annex_b.txt": b"Night shift staffing rules live in appendix nine.",
        "annex_c.txt": b"The greenhouse humidity logs are archived monthly.",
        "annex_d.txt": b"Visitor badges are reissued at the west gate desk.",
    }
    for name, content in extras.items():
        upload = await client.post(
            f"/workspaces/{workspace_id}/documents", files={"file": (name, content)}
        )
        assert upload.status_code == 202
    # Missed-source downvotes -> retrieval_miss -> a top_k widening (knob-only).
    await _downvoted_traces(
        client,
        workspace_id,
        ["Where is the dock ledger?", "Who staffs the night shift?", "Where are the logs?"],
        {"rating": "down", "missed_source": "the annex"},
    )

    # The cripple: answers are good only when enough evidence reaches the
    # prompt. top_k=5 caps the incumbent at 5 chunks; the candidate's top_k=10
    # brings all 7.
    def reply_fn(prompt: Prompt) -> str:
        return "It is so [1]." if prompt.user.count("] (chunk ") >= 6 else "I cannot say."

    rag.provider.reply_fn = reply_fn

    score_before = (await client.post(f"/workspaces/{workspace_id}/evaluate")).json()[
        "overall_score"
    ]

    run = await _run_loop(client, workspace_id)
    assert run["status"] == "promoted", run.get("error")
    assert run["incumbent_version"] == 1
    assert run["promoted_version"] == 2
    verdict = run["verdict"]
    assert verdict["verdict"] == "promote"  # knob-only: landed itself
    assert verdict["changed_keys"] == ["retrieval.top_k"]
    assert verdict["promote"] is True
    assert verdict["quality_significant"] is True
    assert verdict["p_value"] <= 0.05
    assert verdict["mean_delta"] > 0
    assert verdict["canon_regressions"] == []
    assert verdict["budget_latency_pass"] is True and verdict["budget_cost_pass"] is True
    assert len(run["evaluator_config_hash"]) == 64

    # The workspace's version ticked, attributed to the loop.
    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 2
    assert active["created_by"] == "loop"
    assert active["harness"]["retrieval"]["top_k"] == 10

    # And the sealed evaluator confirms the workspace really got better.
    score_after = (await client.post(f"/workspaces/{workspace_id}/evaluate")).json()[
        "overall_score"
    ]
    assert score_after > score_before


async def _queue_a_prompt_proposal(
    rag: RagFakes, client: httpx.AsyncClient, workspace_id: str
) -> dict[str, Any]:
    """Corrected downvotes -> wrong_answer -> grounding rule (prompt.*), with a
    real quality delta so the gates pass; the tier parks it for a human.
    Returns the terminal run."""
    await _downvoted_traces(
        client,
        workspace_id,
        ["Is the station coal powered?", "Does the harbor close on Sundays?", "Is it a cactus?"],
        {"rating": "down", "correction": "that is wrong"},
    )

    def reply_fn(prompt: Prompt) -> str:
        return "It is so [1]." if GROUNDING_RULE in prompt.system else "I cannot say."

    rag.provider.reply_fn = reply_fn
    return await _run_loop(client, workspace_id)


async def test_a_prompt_change_queues_for_a_human_and_approval_lands_it(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "team")
    workspace_id = await _fixture_workspace(client)
    run = await _queue_a_prompt_proposal(rag, client, workspace_id)

    assert run["status"] == "queued_for_human", run.get("error")
    assert run["promoted_version"] is None
    verdict = run["verdict"]
    assert verdict["verdict"] == "queue_for_human"
    assert verdict["promote"] is True  # the gates passed; the tier parked it
    assert verdict["changed_keys"] == ["prompt.answer_rules"]

    # Nothing landed without a human.
    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 1

    # Artifacts: snapshotted exemplars, parked proposal.
    [report] = [
        r
        for r in (await client.get(f"/workspaces/{workspace_id}/weakness-reports")).json()
        if r["kind"] == "wrong_answer"
    ]
    for exemplar in report["exemplars"]:
        assert exemplar["query_text"]  # snapshot, not a trace reference
        assert exemplar["correction"] == "that is wrong"
        assert len(exemplar["prompt_hash"]) == 64
    [proposal] = (await client.get(f"/workspaces/{workspace_id}/proposals")).json()
    assert proposal["status"] == "pending_review"
    assert [c["key"] for c in proposal["changes"]] == ["prompt.answer_rules"]
    candidate = yaml.safe_load(proposal["candidate_yaml"])
    assert GROUNDING_RULE in candidate["prompt"]["answer_rules"]

    # The human lands it: version ticks, still attributed to the loop.
    approved = await client.post(
        f"/workspaces/{workspace_id}/proposals/{proposal['id']}/approve"
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "promoted"
    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 2
    assert active["created_by"] == "loop"
    assert GROUNDING_RULE in active["harness"]["prompt"]["answer_rules"]

    # The queue entry is consumed - a second approval has nothing to approve.
    again = await client.post(f"/workspaces/{workspace_id}/proposals/{proposal['id']}/approve")
    assert again.status_code == 409


async def test_a_queued_proposal_can_be_rejected_by_the_human(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "team")
    workspace_id = await _fixture_workspace(client)
    run = await _queue_a_prompt_proposal(rag, client, workspace_id)
    assert run["status"] == "queued_for_human", run.get("error")

    [proposal] = (await client.get(f"/workspaces/{workspace_id}/proposals")).json()
    rejected = await client.post(
        f"/workspaces/{workspace_id}/proposals/{proposal['id']}/reject"
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 1
    # Rejected means rejected - it cannot be approved afterwards.
    approve = await client.post(f"/workspaces/{workspace_id}/proposals/{proposal['id']}/approve")
    assert approve.status_code == 409


async def test_approving_a_proposal_after_the_workspace_moved_on_is_409(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "team")
    workspace_id = await _fixture_workspace(client)
    run = await _queue_a_prompt_proposal(rag, client, workspace_id)
    assert run["status"] == "queued_for_human", run.get("error")
    [proposal] = (await client.get(f"/workspaces/{workspace_id}/proposals")).json()

    # A human edits the harness meanwhile: the proposal's base is now stale.
    harness = (await client.get(f"/workspaces/{workspace_id}/harness")).json()["harness"]
    harness["retrieval"]["top_k"] = 7
    created = await client.post(
        f"/workspaces/{workspace_id}/harness", json={"harness": harness, "comment": "manual"}
    )
    assert created.status_code == 201
    activated = await client.post(
        f"/workspaces/{workspace_id}/harness/activate", json={"version": 2}
    )
    assert activated.status_code == 200

    stale = await client.post(f"/workspaces/{workspace_id}/proposals/{proposal['id']}/approve")
    assert stale.status_code == 409
    assert "moved on" in stale.json()["detail"]


async def test_no_quality_delta_is_rejected_and_nothing_activates(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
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
    assert run["verdict"]["verdict"] == "reject"
    assert run["verdict"]["quality_significant"] is False

    active = (await client.get(f"/workspaces/{workspace_id}/harness")).json()
    assert active["version"] == 1  # the pointer never moved
    [proposal] = (await client.get(f"/workspaces/{workspace_id}/proposals")).json()
    assert proposal["status"] == "rejected"
    assert [c["key"] for c in proposal["changes"]] == ["retrieval.top_k"]


async def test_a_corpus_change_after_tracing_aborts_on_fidelity(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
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
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
    response = await client.post("/workspaces", json={"name": "quiet", "mode": "docs_qa"})
    workspace_id = response.json()["id"]
    run = await _run_loop(client, workspace_id)
    assert run["status"] == "no_weakness"
    assert (await client.get(f"/workspaces/{workspace_id}/weakness-reports")).json() == []


async def test_a_second_concurrent_run_is_409(rag: RagFakes, make_client: ClientFactory) -> None:
    from app.db import get_sessionmaker
    from app.models import LoopRun

    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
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
    org = _org()
    client = make_client(org)
    await set_org_plan(org, "pro")
    response = await client.post("/workspaces", json={"name": "list", "mode": "docs_qa"})
    workspace_id = response.json()["id"]
    first = await _run_loop(client, workspace_id)
    second = await _run_loop(client, workspace_id)
    listed = (await client.get(f"/workspaces/{workspace_id}/loop/runs")).json()
    assert [r["id"] for r in listed] == [second["id"], first["id"]]

    ghost = await client.get(f"/workspaces/{workspace_id}/loop/runs/{uuid.uuid4()}")
    assert ghost.status_code == 404
