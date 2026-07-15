"""POST /workspaces/{id}/evaluate + report history.

Acceptance (Prompt 6): a fixture workspace with 5 golden items produces a
STABLE score on repeated runs with a stubbed judge.
"""

import uuid
from pathlib import Path

import httpx

from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _fixture_workspace(client: httpx.AsyncClient) -> str:
    """A workspace with the golden corpus ingested and 5 golden items."""
    response = await client.post("/workspaces", json={"name": "E", "mode": "docs_qa"})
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


async def test_five_item_evaluation_is_stable_across_runs(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)

    first = await client.post(f"/workspaces/{workspace_id}/evaluate")
    assert first.status_code == 201
    report = first.json()
    assert report["item_count"] == 5
    assert len(report["items"]) == 5
    assert report["harness_version"] == 1
    assert len(report["evaluator_config_hash"]) == 64
    assert 0.0 <= report["overall_score"] <= 1.0
    for item in report["items"]:
        assert item["judge_score"] == 0.9  # the stubbed judge's verdict
        assert item["checks"]["citations_present"] is True
        assert item["checks"]["citations_resolve"] is True

    second = await client.post(f"/workspaces/{workspace_id}/evaluate")
    assert second.status_code == 201
    # Determinism: identical pipeline + stubbed judge → identical scores and hash.
    assert second.json()["overall_score"] == report["overall_score"]
    assert second.json()["evaluator_config_hash"] == report["evaluator_config_hash"]
    assert [i["item_score"] for i in second.json()["items"]] == [
        i["item_score"] for i in report["items"]
    ]


async def test_report_history_lists_newest_first(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)
    first = (await client.post(f"/workspaces/{workspace_id}/evaluate")).json()
    second = (await client.post(f"/workspaces/{workspace_id}/evaluate")).json()

    history = await client.get(f"/workspaces/{workspace_id}/eval-reports")
    assert history.status_code == 200
    ids = [r["id"] for r in history.json()]
    assert set(ids) == {first["id"], second["id"]}
    stamps = [r["created_at"] for r in history.json()]
    assert stamps == sorted(stamps, reverse=True)
    assert all("items" not in r for r in history.json())  # summaries only

    detail = await client.get(f"/workspaces/{workspace_id}/eval-reports/{first['id']}")
    assert detail.status_code == 200
    assert len(detail.json()["items"]) == 5

    ghost = await client.get(f"/workspaces/{workspace_id}/eval-reports/{uuid.uuid4()}")
    assert ghost.status_code == 404


async def test_evaluating_without_active_items_is_422(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "empty", "mode": "docs_qa"})
    workspace_id = response.json()["id"]
    result = await client.post(f"/workspaces/{workspace_id}/evaluate")
    assert result.status_code == 422


async def test_pending_review_drafts_are_not_evaluated(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)
    # Add a thumbs-down draft; it must not change the evaluated item count.
    answer = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "bad?"})
    assert answer.status_code == 200
    [trace] = (await client.get(f"/workspaces/{workspace_id}/traces")).json()
    await client.post(f"/traces/{trace['id']}/feedback", json={"rating": "down"})

    report = (await client.post(f"/workspaces/{workspace_id}/evaluate")).json()
    assert report["item_count"] == 5


async def test_a_malformed_judge_verdict_is_a_502_not_a_fake_score(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = await _fixture_workspace(client)
    rag.judge.reply = "I refuse to answer in JSON."
    result = await client.post(f"/workspaces/{workspace_id}/evaluate")
    assert result.status_code == 502
    # No report was stored for the failed run.
    history = await client.get(f"/workspaces/{workspace_id}/eval-reports")
    assert history.json() == []
