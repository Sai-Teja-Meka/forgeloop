"""answer_question(): the composed query pipeline over injected ports."""

import uuid

from app.kernel.build_prompt import BEGIN_DATA
from app.kernel.pipeline import answer_question
from tests.fakes import (
    FakeEmbedder,
    FakeProvider,
    FakeVectorSearch,
    make_harness,
    make_scored_chunk,
)

WS = uuid.uuid4()


async def test_full_compose_returns_resolving_citations() -> None:
    rows = [
        make_scored_chunk(text="alpha facts", score=0.9),
        make_scored_chunk(text="beta facts", score=0.7),
    ]
    search = FakeVectorSearch(rows)
    provider = FakeProvider("Alpha [1] and beta [2].")

    result = await answer_question(
        "what about alpha?",
        WS,
        make_harness(),
        embedder=FakeEmbedder(),
        search=search,
        provider=provider,
    )

    assert result.rewritten_query == "what about alpha?"  # rewrite disabled: untouched
    assert {c.chunk_id for c in result.cited.citations} == {r.chunk_id for r in rows}
    assert result.chunks == tuple(sorted(rows, key=lambda r: -r.score))
    # The harness drove retrieval and generation.
    assert search.calls[0]["top_k"] == 5
    assert search.calls[0]["workspace_id"] == WS
    assert provider.calls[0]["model"] == "llama3.2"
    # The provider saw fenced data, not bare instructions.
    assert BEGIN_DATA in provider.calls[0]["prompt"].user
    assert "alpha facts" not in provider.calls[0]["prompt"].system


async def test_rewrite_branch_is_honored_when_enabled() -> None:
    harness = make_harness(query={"rewrite_enabled": True})
    result = await answer_question(
        "  spaced    out   query ",
        WS,
        harness,
        embedder=FakeEmbedder(),
        search=FakeVectorSearch([make_scored_chunk()]),
        provider=FakeProvider("ok [1]"),
    )
    assert result.rewritten_query == "spaced out query"


async def test_zero_retrieved_chunks_still_answers_with_no_citations() -> None:
    result = await answer_question(
        "unknown topic?",
        WS,
        make_harness(),
        embedder=FakeEmbedder(),
        search=FakeVectorSearch([]),
        provider=FakeProvider("I do not know [1]."),
    )
    assert result.chunks == ()
    assert result.cited.citations == ()  # marker [1] has no chunk to bind to
