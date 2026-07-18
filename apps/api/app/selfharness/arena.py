"""The validation arena: interleaved paired replays, fidelity-checked.

Design invariants (the Prompt-7 amendments, made executable):

- INTERLEAVED: each query runs incumbent-then-candidate back to back
  (A,B,A,B...), in one process on one machine, so environment drift lands on
  both sides equally instead of biasing whichever side ran later.
- WARM-UP: one unmeasured replay per side precedes the measured run, so
  cold-start effects (connection pools, model loads) never reach the budget
  gates. Nothing from warm-up is scored or measured.
- REPLAY FIDELITY: before scoring an incumbent replay of a traced query, the
  prompt is recomputed through build_prompt and its fingerprint compared to
  the hash stored on the trace. A mismatch means the corpus or harness moved
  under our feet - the arena aborts loudly rather than compare fiction.
- COMPARABILITY: both sides' evaluator_config_hash goes through
  assert_comparable before any comparison (the kernel gate asserts again).
- Scoring itself is kernel-owned (score_quality, decide_promotion); this
  module only orchestrates replays.
"""

import uuid
from collections.abc import Sequence

from pydantic import BaseModel, Field

from app.kernel import (
    DEFAULT_GATE,
    ArenaItemScore,
    ChatProvider,
    Embedder,
    EvaluatorConfig,
    GateConfig,
    GateDecision,
    GoldenSpec,
    Harness,
    QueryResult,
    VectorSearch,
    answer_question,
    assert_comparable,
    build_prompt,
    decide_promotion,
    evaluator_config_hash,
    score_quality,
)
from app.traces import prompt_fingerprint


class ArenaError(RuntimeError):
    """The arena could not produce a trustworthy comparison."""


class ArenaFidelityError(ArenaError):
    """An incumbent replay did not reproduce the traced prompt; aborting."""


class ReplaySpec(BaseModel, frozen=True):
    """One paired query. Golden items carry expectations; traced exemplars
    carry the stored prompt hash their incumbent replay must reproduce."""

    query_id: str = Field(min_length=1)
    spec: GoldenSpec
    canon: bool = False
    trace_prompt_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class ArenaSideResult(BaseModel, frozen=True):
    evaluator_config_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    items: tuple[ArenaItemScore, ...]


class ArenaOutcome(BaseModel, frozen=True):
    decision: GateDecision
    incumbent: ArenaSideResult
    candidate: ArenaSideResult


def _assert_replay_fidelity(spec: ReplaySpec, incumbent: Harness, result: QueryResult) -> None:
    """Amendment 3: recompute the prompt through build_prompt and refuse to
    score an incumbent replay that failed to reproduce the traced prompt."""
    if spec.trace_prompt_hash is None:
        return
    recomputed = prompt_fingerprint(build_prompt(incumbent, result.rewritten_query, result.chunks))
    if recomputed != spec.trace_prompt_hash:
        raise ArenaFidelityError(
            f"incumbent replay of {spec.query_id!r} produced prompt hash "
            f"{recomputed[:12]}... but the trace recorded {spec.trace_prompt_hash[:12]}...; "
            "the corpus or harness changed since the trace was recorded - aborting the "
            "arena run, its comparison would be fiction"
        )


async def run_arena(
    replays: Sequence[ReplaySpec],
    workspace_id: uuid.UUID,
    incumbent: Harness,
    candidate: Harness,
    *,
    stored_incumbent: Harness,
    stored_candidate: Harness,
    embedder: Embedder,
    search: VectorSearch,
    incumbent_provider: ChatProvider,
    candidate_provider: ChatProvider,
    judge: ChatProvider,
    config: EvaluatorConfig,
    rubric: str,
    gate: GateConfig = DEFAULT_GATE,
) -> ArenaOutcome:
    """Replay every query on both sides and hand the kernel gate the scores.

    `incumbent`/`candidate` must be the EFFECTIVE harnesses (settings
    overrides applied through the same path production queries use) - they
    drive the replays. `stored_incumbent`/`stored_candidate` are the ledger
    pair the kernel diffs for the promotion tier: overrides could mask a
    provider/model change that WOULD land in the ledger, so the tier must
    classify what is stored, not what is momentarily effective.
    """
    if not replays:
        raise ArenaError("cannot run an arena with zero replays")
    ids = [replay.query_id for replay in replays]
    if len(set(ids)) != len(ids):
        raise ArenaError("replay query_ids must be unique")

    async def replay_once(
        spec: GoldenSpec, harness: Harness, provider: ChatProvider
    ) -> QueryResult:
        return await answer_question(
            spec.question,
            workspace_id,
            harness,
            embedder=embedder,
            search=search,
            provider=provider,
        )

    # Warm-up: one discarded replay per side, incumbent first - the same order
    # the measured interleave uses, so neither side keeps a cold-start edge.
    await replay_once(replays[0].spec, incumbent, incumbent_provider)
    await replay_once(replays[0].spec, candidate, candidate_provider)

    incumbent_items: list[ArenaItemScore] = []
    candidate_items: list[ArenaItemScore] = []
    for replay in replays:
        # A: incumbent...
        result_a = await replay_once(replay.spec, incumbent, incumbent_provider)
        _assert_replay_fidelity(replay, incumbent, result_a)
        quality_a = await score_quality(
            replay.spec, result_a, judge=judge, config=config, rubric=rubric
        )
        incumbent_items.append(
            ArenaItemScore(
                query_id=replay.query_id,
                quality=quality_a.quality,
                canon=replay.canon,
                latency_ms=result_a.cited.answer.usage.latency_ms,
                cost_usd=result_a.cited.answer.usage.cost_usd,
            )
        )
        # ...B: candidate, immediately after, same machine, same session.
        result_b = await replay_once(replay.spec, candidate, candidate_provider)
        quality_b = await score_quality(
            replay.spec, result_b, judge=judge, config=config, rubric=rubric
        )
        candidate_items.append(
            ArenaItemScore(
                query_id=replay.query_id,
                quality=quality_b.quality,
                canon=replay.canon,
                latency_ms=result_b.cited.answer.usage.latency_ms,
                cost_usd=result_b.cited.answer.usage.cost_usd,
            )
        )

    incumbent_side = ArenaSideResult(
        evaluator_config_hash=evaluator_config_hash(config, rubric),
        items=tuple(incumbent_items),
    )
    candidate_side = ArenaSideResult(
        evaluator_config_hash=evaluator_config_hash(config, rubric),
        items=tuple(candidate_items),
    )
    # Amendment 4: identical judges on both sides, or no comparison at all.
    assert_comparable(incumbent_side.evaluator_config_hash, candidate_side.evaluator_config_hash)
    decision = decide_promotion(
        incumbent_side.items,
        candidate_side.items,
        incumbent_hash=incumbent_side.evaluator_config_hash,
        candidate_hash=candidate_side.evaluator_config_hash,
        config=gate,
        incumbent_harness=stored_incumbent,
        candidate_harness=stored_candidate,
    )
    return ArenaOutcome(decision=decision, incumbent=incumbent_side, candidate=candidate_side)
