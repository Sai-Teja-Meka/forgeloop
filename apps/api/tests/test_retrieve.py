"""retrieve(): validates inputs, re-sorts by score desc, truncates to top_k."""

import uuid

import pytest

from app.kernel.retrieve import retrieve
from app.kernel.types import RetrievalFilters
from tests.fakes import FakeVectorSearch, make_scored_chunk

WS = uuid.uuid4()
VEC = [0.1, 0.2, 0.3]
NO_FILTERS = RetrievalFilters()


async def test_reorders_misordered_port_output() -> None:
    rows = [
        make_scored_chunk(ord_=0, text="low", score=0.2),
        make_scored_chunk(ord_=1, text="high", score=0.9),
        make_scored_chunk(ord_=2, text="mid", score=0.5),
    ]
    result = await retrieve(WS, VEC, 3, NO_FILTERS, FakeVectorSearch(rows))
    assert [c.score for c in result] == [0.9, 0.5, 0.2]


async def test_truncates_to_top_k() -> None:
    rows = [make_scored_chunk(ord_=i, text=f"c{i}", score=i / 10) for i in range(6)]
    result = await retrieve(WS, VEC, 2, NO_FILTERS, FakeVectorSearch(rows))
    assert len(result) == 2
    assert [c.score for c in result] == [0.5, 0.4]


async def test_equal_scores_tie_break_deterministically() -> None:
    rows = [make_scored_chunk(ord_=i, text=f"t{i}", score=0.5) for i in range(3)]
    once = await retrieve(WS, VEC, 3, NO_FILTERS, FakeVectorSearch(rows))
    twice = await retrieve(WS, VEC, 3, NO_FILTERS, FakeVectorSearch(list(reversed(rows))))
    assert [c.chunk_id for c in once] == [c.chunk_id for c in twice]


@pytest.mark.parametrize("top_k", [0, -1])
async def test_rejects_non_positive_top_k(top_k: int) -> None:
    with pytest.raises(ValueError):
        await retrieve(WS, VEC, top_k, NO_FILTERS, FakeVectorSearch())


async def test_rejects_empty_query_vector() -> None:
    with pytest.raises(ValueError):
        await retrieve(WS, [], 5, NO_FILTERS, FakeVectorSearch())


async def test_forwards_arguments_to_the_port() -> None:
    search = FakeVectorSearch()
    filters = RetrievalFilters(document_ids=(uuid.uuid4(),))
    await retrieve(WS, VEC, 7, filters, search)
    assert search.calls == [
        {"workspace_id": WS, "query_vec": VEC, "top_k": 7, "filters": filters}
    ]
