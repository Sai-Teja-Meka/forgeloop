"""The sealed evaluator: deterministic checks, judge parsing, blending, hashing.

Hermetic — every dependency is a fake; no DB, no network.
"""

import json
import uuid
from typing import Any

import pytest

from app.kernel import (
    Answer,
    Citation,
    CitedAnswer,
    EvaluatorConfig,
    EvaluatorWeights,
    GoldenSpec,
    IncomparableReportsError,
    JudgeParseError,
    QueryResult,
    Usage,
    assert_comparable,
    deterministic_checks,
    evaluate_golden_set,
    evaluator_config_hash,
    fact_present,
    judge_item,
    load_rubric,
)
from app.kernel.errors import EvaluatorError
from tests.fakes import (
    FakeEmbedder,
    FakeProvider,
    FakeVectorSearch,
    make_harness,
    make_scored_chunk,
)

CONFIG = EvaluatorConfig(judge_provider="ollama", judge_model="llama3.2")

THRESHOLD = CONFIG.fact_match_threshold


def judge_reply(score: float = 0.9, reasons: list[str] | None = None) -> str:
    return json.dumps({"score": score, "reasons": reasons if reasons is not None else ["ok"]})


def make_result(
    *,
    answer_text: str = "The reactor is fusion powered [1].",
    with_citation: bool = True,
    citation_chunk_id: uuid.UUID | None = None,
    latency_ms: int = 50,
    cost_usd: float = 0.001,
) -> tuple[QueryResult, uuid.UUID]:
    """A hand-built pipeline result over one retrieved chunk; returns its doc id."""
    document_id = uuid.uuid4()
    chunk = make_scored_chunk(text="fusion reactor specs", document_id=document_id)
    citations: tuple[Citation, ...] = ()
    if with_citation:
        citations = (
            Citation(
                marker=1,
                chunk_id=citation_chunk_id if citation_chunk_id is not None else chunk.chunk_id,
                claim=answer_text,
            ),
        )
    result = QueryResult(
        cited=CitedAnswer(
            answer=Answer(
                text=answer_text,
                provider="ollama",
                model="llama3.2",
                usage=Usage(
                    input_tokens=10,
                    output_tokens=20,
                    cost_usd=cost_usd,
                    latency_ms=latency_ms,
                ),
            ),
            citations=citations,
        ),
        chunks=(chunk,),
        rewritten_query="q",
    )
    return result, document_id


def spec(**overrides: Any) -> GoldenSpec:
    base: dict[str, Any] = {"item_id": uuid.uuid4(), "question": "How is the station powered?"}
    base.update(overrides)
    return GoldenSpec.model_validate(base)


# ── fact_present ─────────────────────────────────────────────────────────────


def test_exact_substring_matches_case_and_whitespace_insensitively() -> None:
    assert fact_present("The  Reactor is\nFUSION powered.", "reactor is fusion powered", THRESHOLD)


def test_near_miss_matches_fuzzily() -> None:
    assert fact_present(
        "Power comes from a fusion-reactor on deck two.", "a fusion reactor", THRESHOLD
    )


def test_unrelated_text_does_not_match() -> None:
    assert not fact_present("The cafeteria serves lunch at noon.", "a fusion reactor", THRESHOLD)


def test_fact_longer_than_text_is_compared_whole() -> None:
    assert not fact_present("fusion", "the station is powered by a large fusion reactor", THRESHOLD)
    assert fact_present("fusion reactor", "fusion reactors", THRESHOLD)


# ── deterministic_checks ─────────────────────────────────────────────────────


def test_all_checks_pass_on_a_clean_result() -> None:
    result, document_id = make_result()
    checks = deterministic_checks(
        spec(
            expected_facts=("fusion powered",),
            required_citation_doc_ids=(document_id,),
            forbidden_claims=("solar panels",),
        ),
        result,
        CONFIG,
    )
    assert checks == {
        "citations_present": True,
        "citations_resolve": True,
        "latency_within_budget": True,
        "cost_within_budget": True,
        "required_docs_cited": True,
        "expected_facts_present": True,
        "forbidden_claims_absent": True,
    }


def test_conditional_checks_absent_when_spec_declares_nothing() -> None:
    result, _ = make_result()
    checks = deterministic_checks(spec(), result, CONFIG)
    assert set(checks) == {
        "citations_present",
        "citations_resolve",
        "latency_within_budget",
        "cost_within_budget",
    }


def test_missing_citations_fail() -> None:
    result, _ = make_result(with_citation=False)
    checks = deterministic_checks(spec(), result, CONFIG)
    assert checks["citations_present"] is False
    assert checks["citations_resolve"] is True  # vacuously: nothing to resolve


def test_citation_to_an_unretrieved_chunk_fails_resolution() -> None:
    result, _ = make_result(citation_chunk_id=uuid.uuid4())
    assert deterministic_checks(spec(), result, CONFIG)["citations_resolve"] is False


def test_required_doc_not_cited_fails() -> None:
    result, _ = make_result()
    checks = deterministic_checks(spec(required_citation_doc_ids=(uuid.uuid4(),)), result, CONFIG)
    assert checks["required_docs_cited"] is False


def test_missing_expected_fact_fails() -> None:
    result, _ = make_result()
    checks = deterministic_checks(spec(expected_facts=("powered by solar panels",)), result, CONFIG)
    assert checks["expected_facts_present"] is False


def test_forbidden_claim_in_answer_fails() -> None:
    result, _ = make_result()
    checks = deterministic_checks(spec(forbidden_claims=("fusion powered",)), result, CONFIG)
    assert checks["forbidden_claims_absent"] is False


def test_budget_overruns_fail() -> None:
    result, _ = make_result(latency_ms=60_000, cost_usd=1.0)
    checks = deterministic_checks(spec(), result, CONFIG)
    assert checks["latency_within_budget"] is False
    assert checks["cost_within_budget"] is False


# ── judge_item ───────────────────────────────────────────────────────────────


async def test_judge_runs_at_temperature_zero_with_the_pinned_model() -> None:
    judge = FakeProvider(reply=judge_reply(0.75, ["grounded", "complete"]))
    score, reasons = await judge_item(judge, CONFIG, load_rubric(), spec(), "answer")
    assert (score, reasons) == (0.75, ("grounded", "complete"))
    [call] = judge.calls
    assert call["temperature"] == 0.0
    assert call["model"] == CONFIG.judge_model
    assert call["prompt"].system == load_rubric()


async def test_judge_reply_wrapped_in_prose_still_parses() -> None:
    judge = FakeProvider(reply=f"Here is my verdict:\n```json\n{judge_reply(1.0)}\n```")
    score, _ = await judge_item(judge, CONFIG, load_rubric(), spec(), "answer")
    assert score == 1.0


@pytest.mark.parametrize(
    "reply",
    [
        "no json here",
        "{not: valid json}",
        '["a", "list"]',
        '{"score": 1.5, "reasons": []}',
        '{"score": -0.1, "reasons": []}',
        '{"score": true, "reasons": []}',
        '{"score": "high", "reasons": []}',
        '{"reasons": ["missing score"]}',
        '{"score": 0.5, "reasons": "not a list"}',
        '{"score": 0.5, "reasons": [1, 2]}',
    ],
)
async def test_malformed_judge_verdicts_raise_rather_than_invent_scores(reply: str) -> None:
    judge = FakeProvider(reply=reply)
    with pytest.raises(JudgeParseError):
        await judge_item(judge, CONFIG, load_rubric(), spec(), "answer")


# ── config hash + comparability ──────────────────────────────────────────────


def test_hash_changes_with_rubric_model_and_weights() -> None:
    rubric = load_rubric()
    base = evaluator_config_hash(CONFIG, rubric)
    assert evaluator_config_hash(CONFIG, rubric + " tampered") != base
    assert evaluator_config_hash(CONFIG.model_copy(update={"judge_model": "other"}), rubric) != base
    reweighted = CONFIG.model_copy(
        update={"weights": EvaluatorWeights(deterministic=1.0, judge=0.0)}
    )
    assert evaluator_config_hash(reweighted, rubric) != base
    assert evaluator_config_hash(CONFIG, rubric) == base  # stable across calls


def test_comparability_is_enforced_in_code() -> None:
    rubric = load_rubric()
    h = evaluator_config_hash(CONFIG, rubric)
    assert_comparable(h, h)
    with pytest.raises(IncomparableReportsError):
        assert_comparable(h, evaluator_config_hash(CONFIG, rubric + "x"))


def test_zero_weights_are_rejected() -> None:
    with pytest.raises(ValueError):
        EvaluatorWeights(deterministic=0.0, judge=0.0)


# ── evaluate_golden_set ──────────────────────────────────────────────────────


def _arena() -> dict[str, Any]:
    """Shared fakes for a two-item evaluation run."""
    chunk = make_scored_chunk(text="the reactor is fusion powered")
    return {
        "specs": [
            spec(expected_facts=("fusion",), canon=True),
            spec(question="Where is the reactor?"),
        ],
        "harness": make_harness(),
        "embedder": FakeEmbedder(),
        "search": FakeVectorSearch([chunk]),
        "provider": FakeProvider(reply="It is fusion powered [1]."),
        "judge": FakeProvider(reply=judge_reply(0.8)),
    }


async def _run(arena: dict[str, Any]) -> Any:
    return await evaluate_golden_set(
        arena["specs"],
        uuid.uuid4(),
        arena["harness"],
        embedder=arena["embedder"],
        search=arena["search"],
        provider=arena["provider"],
        judge=arena["judge"],
        config=CONFIG,
        rubric=load_rubric(),
    )


async def test_outcome_blends_deterministic_and_judge_scores() -> None:
    outcome = await _run(_arena())
    assert len(outcome.items) == 2
    for item in outcome.items:
        # All deterministic checks pass and the judge said 0.8 → 0.5*1.0 + 0.5*0.8.
        assert item.deterministic_score == 1.0
        assert item.judge_score == 0.8
        assert item.item_score == pytest.approx(0.9)
    assert outcome.overall_score == pytest.approx(0.9)
    assert outcome.evaluator_config_hash == evaluator_config_hash(CONFIG, load_rubric())
    assert outcome.items[0].canon is True
    assert outcome.items[1].canon is False


async def test_evaluation_is_deterministic_across_runs() -> None:
    arena = _arena()
    first = await _run(arena)
    second = await _run(arena)
    # item_ids match because the same specs are reused; everything else must too.
    assert first.model_dump() == second.model_dump()


async def test_empty_golden_set_is_refused() -> None:
    arena = _arena()
    arena["specs"] = []
    with pytest.raises(EvaluatorError):
        await _run(arena)
