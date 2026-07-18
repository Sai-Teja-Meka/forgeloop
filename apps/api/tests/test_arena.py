"""The validation arena: interleaving, warm-up exclusion, replay fidelity,
and comparability. Hermetic - every port is a fake."""

import uuid
from typing import Any

import pytest

from app.kernel import (
    EvaluatorConfig,
    GoldenSpec,
    Prompt,
    build_prompt,
    evaluator_config_hash,
    rewrite_query,
)
from app.selfharness.arena import (
    ArenaError,
    ArenaFidelityError,
    ReplaySpec,
    run_arena,
)
from app.traces import prompt_fingerprint
from tests.fakes import (
    FakeEmbedder,
    FakeProvider,
    FakeVectorSearch,
    make_harness,
    make_scored_chunk,
)

CONFIG = EvaluatorConfig(judge_provider="ollama", judge_model="llama3.2")
RUBRIC = "grade fairly"

WORKSPACE = uuid.uuid4()

CHUNKS = [make_scored_chunk(text="fusion reactor specs")]

CANDIDATE = make_harness(
    prompt={
        "system_blocks": ["You are a careful assistant."],
        "answer_rules": ["Answer only from the retrieved data.", "CANDIDATE-MARKER rule."],
        "refusal_rules": [],
    }
)

# A knob-only candidate: eligible for the gate's auto-promote tier.
KNOB_CANDIDATE = make_harness(
    retrieval={"top_k": 10, "hybrid_alpha": 0.0, "rerank_enabled": False}
)


class TaggedProvider(FakeProvider):
    """Appends its tag to a shared log on every completion, so tests can
    assert the exact A/B execution order across both sides."""

    def __init__(self, tag: str, order_log: list[str], reply: str) -> None:
        super().__init__(reply=reply)
        self._tag = tag
        self._order_log = order_log

    async def complete(self, prompt: Prompt, **kwargs: Any) -> Any:
        self._order_log.append(self._tag)
        return await super().complete(prompt, **kwargs)


def replays(n: int) -> list[ReplaySpec]:
    return [
        ReplaySpec(query_id=f"q{i}", spec=GoldenSpec(item_id=uuid.uuid4(), question=f"q{i}?"))
        for i in range(n)
    ]


async def arena(
    specs: list[ReplaySpec],
    *,
    incumbent_reply: str = "It is so [1].",
    candidate_reply: str = "It is so [1].",
    candidate: Any = None,
    order_log: list[str] | None = None,
) -> tuple[Any, TaggedProvider, TaggedProvider, FakeProvider]:
    log = order_log if order_log is not None else []
    incumbent_provider = TaggedProvider("A", log, incumbent_reply)
    candidate_provider = TaggedProvider("B", log, candidate_reply)
    judge = FakeProvider(reply='{"score": 0.9, "reasons": ["ok"]}')
    candidate_harness = candidate if candidate is not None else CANDIDATE
    outcome = await run_arena(
        specs,
        WORKSPACE,
        make_harness(),
        candidate_harness,
        # No settings overrides in these tests: effective == stored.
        stored_incumbent=make_harness(),
        stored_candidate=candidate_harness,
        embedder=FakeEmbedder(),
        search=FakeVectorSearch(CHUNKS),
        incumbent_provider=incumbent_provider,
        candidate_provider=candidate_provider,
        judge=judge,
        config=CONFIG,
        rubric=RUBRIC,
    )
    return outcome, incumbent_provider, candidate_provider, judge


async def test_replays_are_strictly_interleaved_a_b() -> None:
    """Amendment 2: A,B,A,B... - warm-up pair first, then one pair per query."""
    order: list[str] = []
    await arena(replays(6), order_log=order)
    assert order == ["A", "B"] * 7  # 1 warm-up pair + 6 measured pairs


async def test_warmup_is_never_scored_or_measured() -> None:
    outcome, incumbent_provider, candidate_provider, judge = await arena(replays(6))
    # 7 completions per side (warm-up + 6), but only 6 scored items per side
    # and only 12 judge calls - the warm-up pair reached neither.
    assert len(incumbent_provider.calls) == 7
    assert len(candidate_provider.calls) == 7
    assert len(outcome.incumbent.items) == 6
    assert len(outcome.candidate.items) == 6
    assert len(judge.calls) == 12


async def test_both_sides_carry_the_identical_evaluator_config_hash() -> None:
    """Amendment 4: assert_comparable runs on the two sides' hashes."""
    outcome, *_ = await arena(replays(6))
    expected = evaluator_config_hash(CONFIG, RUBRIC)
    assert outcome.incumbent.evaluator_config_hash == expected
    assert outcome.candidate.evaluator_config_hash == expected
    assert outcome.decision.evaluator_config_hash == expected


async def test_a_knob_only_quality_win_lands_itself() -> None:
    win, *_ = await arena(
        replays(6), incumbent_reply="No idea.", candidate=KNOB_CANDIDATE
    )  # uncited incumbent
    assert win.decision.promote is True
    assert win.decision.verdict == "promote"
    assert win.decision.changed_keys == ("retrieval.top_k",)
    assert win.decision.mean_delta > 0


async def test_a_prompt_change_win_queues_for_a_human() -> None:
    """The gates pass, but the seal's tier policy says a human lands it."""
    win, *_ = await arena(replays(6), incumbent_reply="No idea.")  # CANDIDATE edits prompt.*
    assert win.decision.promote is True
    assert win.decision.verdict == "queue_for_human"
    # CANDIDATE edits answer_rules and empties refusal_rules - both are prompt.*.
    assert win.decision.changed_keys == ("prompt.answer_rules", "prompt.refusal_rules")


async def test_identical_sides_reject() -> None:
    tie, *_ = await arena(replays(6))
    assert tie.decision.promote is False
    assert tie.decision.verdict == "reject"
    assert tie.decision.mean_delta == 0.0


async def test_incumbent_replay_fidelity_mismatch_aborts_loudly() -> None:
    """Amendment 3: a traced query whose incumbent replay does not reproduce
    the stored prompt hash aborts the whole run."""
    specs = replays(5)
    specs.append(
        ReplaySpec(
            query_id="trace:stale",
            spec=GoldenSpec(item_id=uuid.uuid4(), question="how?"),
            trace_prompt_hash="e" * 64,  # not what the replay will produce
        )
    )
    with pytest.raises(ArenaFidelityError, match="trace:stale"):
        await arena(specs)


async def test_matching_trace_hash_passes_fidelity() -> None:
    incumbent = make_harness()
    question = "how is the station powered?"
    expected = prompt_fingerprint(
        build_prompt(incumbent, rewrite_query(question, incumbent), CHUNKS)
    )
    specs = replays(5)
    specs.append(
        ReplaySpec(
            query_id="trace:fresh",
            spec=GoldenSpec(item_id=uuid.uuid4(), question=question),
            trace_prompt_hash=expected,
        )
    )
    outcome, *_ = await arena(specs)
    assert outcome.decision.item_count == 6


async def test_candidate_prompts_are_not_fidelity_checked() -> None:
    """The candidate is SUPPOSED to produce different prompts; only the
    incumbent replay must reproduce the traced prompt."""
    incumbent = make_harness()
    question = "how?"
    expected = prompt_fingerprint(
        build_prompt(incumbent, rewrite_query(question, incumbent), CHUNKS)
    )
    # Sanity: the candidate harness would hash differently.
    candidate_hash = prompt_fingerprint(
        build_prompt(CANDIDATE, rewrite_query(question, CANDIDATE), CHUNKS)
    )
    assert candidate_hash != expected

    specs = [
        ReplaySpec(
            query_id="trace:only",
            spec=GoldenSpec(item_id=uuid.uuid4(), question=question),
            trace_prompt_hash=expected,
        )
    ]
    outcome, *_ = await arena(specs)  # must not raise
    assert outcome.decision.item_count == 1


def test_the_shadow_sampler_never_selects_external_exemplars() -> None:
    """Fuel, never evidence: external exemplars must not reach the replay set."""
    from app.selfharness.loop import exemplar_replays
    from app.selfharness.miner import WeaknessExemplar

    pipeline_id, external_id = uuid.uuid4(), uuid.uuid4()
    exemplars = [
        WeaknessExemplar(
            trace_id=pipeline_id,
            query_text="ours?",
            answer_summary="a",
            prompt_hash="a" * 64,
            source="pipeline",
        ),
        WeaknessExemplar(
            trace_id=external_id,
            query_text="theirs?",
            answer_summary="b",
            prompt_hash="b" * 64,
            source="external",
        ),
    ]
    specs = exemplar_replays(exemplars)
    assert [spec.query_id for spec in specs] == [f"trace:{pipeline_id}"]
    assert all(str(external_id) not in spec.query_id for spec in specs)
    # The selected pipeline exemplar keeps its fidelity hash; nothing carries
    # the foreign one.
    assert specs[0].trace_prompt_hash == "a" * 64


async def test_zero_or_duplicate_replays_are_refused() -> None:
    with pytest.raises(ArenaError, match="zero"):
        await arena([])
    doubled = replays(2)
    doubled[1] = doubled[1].model_copy(update={"query_id": "q0"})
    with pytest.raises(ArenaError, match="unique"):
        await arena(doubled)
