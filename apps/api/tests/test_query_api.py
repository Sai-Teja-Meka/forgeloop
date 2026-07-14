"""Query endpoint: both Prompt-3 acceptance criteria plus error mapping.

Acceptance #1: ingesting the fixture corpus twice produces identical chunk hashes.
Acceptance #2: a fixture question returns an answer whose citations resolve to
real chunks (ids exist in the chunks table).
"""

import uuid
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from sqlalchemy import select

from app import deps
from app.db import get_sessionmaker
from app.kernel.errors import ProviderError
from app.kernel.types import Answer, Prompt, ProviderName
from app.models import Chunk, Organization, Workspace
from app.modes import mode_template_yaml
from app.settings import get_settings
from tests.conftest import ClientFactory, RagFakes

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _create_workspace(client: object, mode: str = "docs_qa") -> str:
    response = await client.post("/workspaces", json={"name": "Q", "mode": mode})  # type: ignore[attr-defined]
    assert response.status_code == 201
    return str(response.json()["id"])


async def _upload(client: object, workspace_id: str, name: str) -> str:
    response = await client.post(  # type: ignore[attr-defined]
        f"/workspaces/{workspace_id}/documents",
        files={"file": (name, (CORPUS / name).read_bytes())},
    )
    assert response.status_code == 202
    return str(response.json()["id"])


async def _hashes_for(document_id: str) -> list[str]:
    async with get_sessionmaker()() as session:
        rows = await session.execute(
            select(Chunk.chunk_hash)
            .where(Chunk.document_id == uuid.UUID(document_id))
            .order_by(Chunk.ord)
        )
        return list(rows.scalars().all())


async def test_reingesting_the_corpus_yields_identical_chunk_hashes(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """Acceptance #1 — determinism proven end-to-end through the upload flow."""
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    for name in ("aurora_station.md", "harbor_manual.txt", "orchid_catalog.csv"):
        first = await _upload(client, workspace_id, name)
        second = await _upload(client, workspace_id, name)
        first_hashes = await _hashes_for(first)
        second_hashes = await _hashes_for(second)
        assert first_hashes, f"{name} produced no chunks"
        assert first_hashes == second_hashes, f"{name} hashes differ between ingests"


async def test_citations_resolve_to_real_chunks(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """Acceptance #2 — citation ids in the answer exist in the chunks table."""
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    for name in ("aurora_station.md", "harbor_manual.txt", "orchid_catalog.csv"):
        await _upload(client, workspace_id, name)

    rag.provider.reply = "Berths A and B need 48 hours notice [1]. See also the guide [2]."
    response = await client.post(
        f"/workspaces/{workspace_id}/query",
        json={"question": "How do large vessels get a berth in Port Halvard?"},
    )
    assert response.status_code == 200
    body = response.json()

    assert body["answer"] == rag.provider.reply
    assert body["provider"] == "ollama"
    assert body["model"] == "llama3.2"  # docs_qa template default
    assert body["harness_version"] == 1  # stamped response metadata
    assert [c["marker"] for c in body["citations"]] == [1, 2]

    retrieved_ids = {c["chunk_id"] for c in body["chunks"]}
    cited_ids = [uuid.UUID(c["chunk_id"]) for c in body["citations"]]
    async with get_sessionmaker()() as session:
        existing = set(
            (
                await session.execute(select(Chunk.id).where(Chunk.id.in_(cited_ids)))
            ).scalars()
        )
    for cited in cited_ids:
        assert cited in existing, f"citation {cited} does not exist in the chunks table"
        assert str(cited) in retrieved_ids

    usage = body["usage"]
    assert set(usage) == {"input_tokens", "output_tokens", "cost_usd", "latency_ms"}
    # The harness drove retrieval: docs_qa top_k is 5.
    assert len(body["chunks"]) <= 5
    # The provider saw fenced data in the user message; retrieved corpus text
    # never reaches the system message (the injection contract).
    prompt = rag.provider.calls[0]["prompt"]
    assert "<<<BEGIN RETRIEVED DATA>>>" in prompt.user
    retrieved_text = body["chunks"][0]["text"]
    assert retrieved_text in prompt.user
    assert retrieved_text not in prompt.system


async def test_workspace_without_a_seeded_harness_is_422(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    org_id = _org()
    client = make_client(org_id)
    # A row inserted around the API (no seed_harness_v1): its pointer defaults
    # to 1 but no harness_versions row exists — the pre-Prompt-4 legacy shape.
    async with get_sessionmaker()() as session:
        session.add(Organization(id=org_id))
        workspace = Workspace(org_id=org_id, name="old", mode="ghost_mode")
        session.add(workspace)
        await session.commit()
        workspace_id = workspace.id

    response = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "hi"})
    assert response.status_code == 422
    assert "no harness version 1" in response.json()["detail"]


async def test_rollback_restores_retrieval_behavior(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    """Prompt-4 acceptance: change top_k in a new version, observe the
    retrieval count change, roll back, observe restoration — with the
    responsible harness version stamped on every answer."""
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    for name in ("aurora_station.md", "harbor_manual.txt", "orchid_catalog.csv"):
        await _upload(client, workspace_id, name)

    async def query() -> tuple[int, int]:
        response = await client.post(
            f"/workspaces/{workspace_id}/query", json={"question": "What is Aurora Station?"}
        )
        assert response.status_code == 200
        body = response.json()
        return len(body["chunks"]), body["harness_version"]

    baseline_chunks, version = await query()
    assert version == 1
    assert baseline_chunks > 1, "docs_qa top_k=5 should retrieve several chunks"

    crippled = yaml.safe_load(mode_template_yaml("docs_qa"))
    crippled["retrieval"]["top_k"] = 1
    created = await client.post(
        f"/workspaces/{workspace_id}/harness",
        json={"harness": crippled, "comment": "cripple retrieval"},
    )
    assert created.status_code == 201
    activated = await client.post(
        f"/workspaces/{workspace_id}/harness/activate", json={"version": 2}
    )
    assert activated.status_code == 200

    assert await query() == (1, 2), "v2 must narrow retrieval to a single chunk"

    rolled_back = await client.post(
        f"/workspaces/{workspace_id}/harness/activate", json={"version": 1}
    )
    assert rolled_back.status_code == 200
    assert await query() == (baseline_chunks, 1), "rollback must restore prior behavior"


async def test_settings_override_swaps_generation_model(
    rag: RagFakes,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FORGELOOP_LLM_MODEL", "custom-model")
    get_settings.cache_clear()

    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    await _upload(client, workspace_id, "aurora_station.md")
    response = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "power?"})
    assert response.status_code == 200
    assert response.json()["model"] == "custom-model"


async def test_unconfigured_provider_is_503(
    rag: RagFakes,
    bypass_app: FastAPI,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Use the REAL provider factory with a global override to a keyless provider.
    del bypass_app.dependency_overrides[deps.get_provider_factory]
    monkeypatch.setenv("FORGELOOP_LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("FORGELOOP_ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()

    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "hi"})
    assert response.status_code == 503
    assert "anthropic" in response.json()["detail"]


class ExplodingProvider:
    @property
    def name(self) -> ProviderName:
        return "ollama"

    async def complete(
        self, prompt: Prompt, *, model: str, temperature: float, max_tokens: int
    ) -> Answer:
        raise ProviderError("ollama exploded", status=500)


async def test_provider_failure_is_502(
    rag: RagFakes, bypass_app: FastAPI, make_client: ClientFactory
) -> None:
    exploding = ExplodingProvider()
    bypass_app.dependency_overrides[deps.get_provider_factory] = lambda: (lambda name: exploding)

    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    await _upload(client, workspace_id, "harbor_manual.txt")
    response = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "hi"})
    assert response.status_code == 502
    assert "exploded" in response.json()["detail"]
