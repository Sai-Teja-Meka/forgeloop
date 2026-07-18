"""Trace classification and exemplar snapshotting. Hermetic (models built in
memory); the full mining flow is covered end-to-end in test_loop_api.py."""

import uuid

from app.models import Trace, TraceFeedback
from app.selfharness.miner import MAX_ANSWER_SUMMARY_CHARS, _exemplar, classify_trace

HASH = "d" * 64


def trace(
    *, citations: bool = True, answer: str = "It is so [1].", source: str = "pipeline"
) -> Trace:
    return Trace(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        source=source,
        harness_version=1,
        mode="docs_qa",
        raw_query="how?",
        rewritten_query="how?",
        retrieved=[],
        prompt_hash=HASH,
        answer=answer,
        citations=[{"marker": 1, "chunk_id": str(uuid.uuid4()), "claim": "so"}]
        if citations
        else [],
        provider="ollama",
        model="llama3.2",
        tokens_in=1,
        tokens_out=1,
        cost_usd=0.0,
        latency_ms=5,
    )


def down(*, correction: str | None = None, missed_source: str | None = None) -> TraceFeedback:
    return TraceFeedback(
        trace_id=uuid.uuid4(),
        user_id="user_dev",
        rating="down",
        correction=correction,
        missed_source=missed_source,
    )


def test_a_missed_source_indicts_retrieval() -> None:
    assert classify_trace(trace(), down(missed_source="the harbor manual")) == "retrieval_miss"


def test_a_missed_source_outranks_a_correction() -> None:
    feedback = down(correction="actually fusion", missed_source="the manual")
    assert classify_trace(trace(), feedback) == "retrieval_miss"


def test_a_correction_indicts_the_answer() -> None:
    assert classify_trace(trace(), down(correction="actually fusion")) == "wrong_answer"


def test_a_bare_downvote_is_generic() -> None:
    assert classify_trace(trace(), down()) == "thumbs_down"


def test_an_uncited_answer_is_a_weakness_even_without_feedback() -> None:
    assert classify_trace(trace(citations=False), None) == "uncited_answer"


def test_a_healthy_trace_classifies_as_none() -> None:
    assert classify_trace(trace(), None) is None


def test_external_traces_are_fuel_via_feedback() -> None:
    """The doctrine: external = minable. Feedback signals classify normally."""
    external = trace(source="external")
    assert classify_trace(external, down(correction="wrong")) == "wrong_answer"
    assert classify_trace(external, down(missed_source="the wiki")) == "retrieval_miss"
    assert classify_trace(external, down()) == "thumbs_down"


def test_the_uncited_answer_contract_is_pipeline_only() -> None:
    """No feedback, no citations: our pipeline broke its citation contract;
    a foreign agent never made that promise."""
    assert classify_trace(trace(citations=False), None) == "uncited_answer"
    assert classify_trace(trace(citations=False, source="external"), None) is None


def test_exemplars_snapshot_the_source() -> None:
    assert _exemplar(trace(source="external"), down()).source == "external"
    assert _exemplar(trace(), down()).source == "pipeline"


def test_exemplars_snapshot_and_truncate() -> None:
    long_answer = "x" * (MAX_ANSWER_SUMMARY_CHARS * 2)
    source = trace(answer=long_answer)
    exemplar = _exemplar(source, down(correction="no"))
    assert exemplar.query_text == source.raw_query
    assert exemplar.answer_summary == "x" * MAX_ANSWER_SUMMARY_CHARS
    assert exemplar.prompt_hash == source.prompt_hash
    assert exemplar.trace_id == source.id
    assert exemplar.rating == "down"
    assert exemplar.correction == "no"
