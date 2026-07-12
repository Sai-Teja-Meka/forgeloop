"""cite(): map [n] markers in the answer back to real chunk ids."""

from app.kernel.cite import cite
from app.kernel.types import Answer, Usage
from tests.fakes import make_scored_chunk

USAGE = Usage(input_tokens=1, output_tokens=1, cost_usd=0.0, latency_ms=1)


def answer(text: str) -> Answer:
    return Answer(text=text, provider="ollama", model="m", usage=USAGE)


def test_markers_map_to_the_right_chunks() -> None:
    chunks = [make_scored_chunk(text="first"), make_scored_chunk(text="second")]
    cited = cite(answer("Alpha is blue [1]. Beta is red [2]."), chunks)
    assert [c.marker for c in cited.citations] == [1, 2]
    assert cited.citations[0].chunk_id == chunks[0].chunk_id
    assert cited.citations[1].chunk_id == chunks[1].chunk_id


def test_claims_are_the_spans_between_markers() -> None:
    chunks = [make_scored_chunk(), make_scored_chunk()]
    cited = cite(answer("Alpha is blue [1]. Beta is red [2]."), chunks)
    assert cited.citations[0].claim == "Alpha is blue [1]."
    assert cited.citations[1].claim == "Beta is red [2]."


def test_out_of_range_markers_are_dropped() -> None:
    cited = cite(answer("Real [1] but fake [9] and zero [0]."), [make_scored_chunk()])
    assert [c.marker for c in cited.citations] == [1]


def test_duplicate_markers_produce_one_citation_each() -> None:
    chunks = [make_scored_chunk()]
    cited = cite(answer("First [1]. Again [1]."), chunks)
    assert [c.marker for c in cited.citations] == [1, 1]
    assert cited.citations[1].claim == "Again [1]."


def test_no_markers_means_no_citations() -> None:
    cited = cite(answer("No citations here."), [make_scored_chunk()])
    assert cited.citations == ()
    assert cited.answer.text == "No citations here."


def test_no_chunks_drops_all_markers() -> None:
    assert cite(answer("Claim [1]."), []).citations == ()
