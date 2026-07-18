"""The promotion gate: paired bootstrap on quality only, budgets as separate gates.

Hermetic. The load-bearing property (tested exhaustively and property-based):
latency/cost can NEVER reach the significance test, so environmental noise can
never produce a promotion.
"""

import json
import uuid

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.kernel import (
    BUDGET_CHECK_NAMES,
    ArenaItemScore,
    EvaluatorBudgets,
    EvaluatorConfig,
    GateConfig,
    GateError,
    GoldenSpec,
    IncomparableReportsError,
    classify_change_tier,
    decide_promotion,
    harness_changed_keys,
    paired_bootstrap_p_value,
    quality_checks,
    score_quality,
)
from tests.fakes import FakeProvider, make_harness
from tests.test_evaluator import make_result

HASH = "a" * 64
OTHER_HASH = "b" * 64

CONFIG = EvaluatorConfig(judge_provider="ollama", judge_model="llama3.2")


def scores(
    qualities: list[float],
    *,
    canon_ids: set[int] | None = None,
    latency_ms: int = 50,
    cost_usd: float = 0.001,
) -> list[ArenaItemScore]:
    return [
        ArenaItemScore(
            query_id=f"q{index}",
            quality=quality,
            canon=index in (canon_ids or set()),
            latency_ms=latency_ms,
            cost_usd=cost_usd,
        )
        for index, quality in enumerate(qualities)
    ]


# ── quality_checks ───────────────────────────────────────────────────────────


def test_quality_checks_strips_exactly_the_budget_checks() -> None:
    checks = {
        "citations_present": True,
        "citations_resolve": False,
        "latency_within_budget": False,
        "cost_within_budget": True,
        "expected_facts_present": True,
    }
    stripped = quality_checks(checks)
    assert set(stripped) == {"citations_present", "citations_resolve", "expected_facts_present"}
    assert not (set(stripped) & BUDGET_CHECK_NAMES)


def test_quality_checks_refuses_a_budget_only_dict() -> None:
    with pytest.raises(GateError):
        quality_checks({"latency_within_budget": True, "cost_within_budget": True})


# ── score_quality ────────────────────────────────────────────────────────────


async def test_score_quality_is_immune_to_latency_and_cost() -> None:
    """The same answer at wildly different latency/cost scores identically."""
    judge = FakeProvider(reply=json.dumps({"score": 0.8, "reasons": ["ok"]}))
    spec = GoldenSpec(item_id=uuid.uuid4(), question="q?")
    fast, _ = make_result(latency_ms=1, cost_usd=0.0)
    slow, _ = make_result(latency_ms=10_000_000, cost_usd=999.0)

    fast_eval = await score_quality(spec, fast, judge=judge, config=CONFIG, rubric="rubric")
    slow_eval = await score_quality(spec, slow, judge=judge, config=CONFIG, rubric="rubric")

    assert fast_eval.quality == slow_eval.quality
    assert not (set(fast_eval.checks) & BUDGET_CHECK_NAMES)


async def test_score_quality_blends_checks_and_judge() -> None:
    judge = FakeProvider(reply=json.dumps({"score": 0.5, "reasons": []}))
    spec = GoldenSpec(item_id=uuid.uuid4(), question="q?")
    result, _ = make_result()  # citations present and resolving -> deterministic 1.0

    evaluation = await score_quality(spec, result, judge=judge, config=CONFIG, rubric="rubric")

    assert evaluation.checks == {"citations_present": True, "citations_resolve": True}
    assert evaluation.judge_score == 0.5
    assert evaluation.quality == pytest.approx(0.75)  # 0.5*1.0 + 0.5*0.5


# ── paired_bootstrap_p_value ─────────────────────────────────────────────────


def test_uniform_improvement_is_significant() -> None:
    p = paired_bootstrap_p_value([0.2] * 6, iterations=500, seed=7)
    assert p < 0.01


def test_zero_deltas_are_never_significant() -> None:
    p = paired_bootstrap_p_value([0.0] * 10, iterations=500, seed=7)
    assert p == pytest.approx(1.0, abs=0.01)


def test_bootstrap_is_deterministic() -> None:
    deltas = [0.1, -0.05, 0.2, 0.0, 0.15]
    first = paired_bootstrap_p_value(deltas, iterations=500, seed=7)
    second = paired_bootstrap_p_value(deltas, iterations=500, seed=7)
    assert first == second


def test_bootstrap_refuses_empty_deltas() -> None:
    with pytest.raises(GateError):
        paired_bootstrap_p_value([], iterations=100, seed=7)


@given(
    st.lists(st.floats(min_value=-1.0, max_value=1.0), min_size=1, max_size=20),
    st.integers(min_value=0, max_value=1000),
)
def test_bootstrap_p_is_always_a_probability(deltas: list[float], seed: int) -> None:
    p = paired_bootstrap_p_value(deltas, iterations=100, seed=seed)
    assert 0.0 < p <= 1.0


# ── decide_promotion ─────────────────────────────────────────────────────────


def test_identical_sides_never_promote() -> None:
    side = scores([0.8] * 6)
    decision = decide_promotion(side, side, incumbent_hash=HASH, candidate_hash=HASH)
    assert decision.promote is False
    assert decision.quality_significant is False
    assert decision.mean_delta == 0.0


def test_uniform_quality_improvement_promotes() -> None:
    decision = decide_promotion(
        scores([0.5] * 6),
        scores([0.8] * 6),
        incumbent_hash=HASH,
        candidate_hash=HASH,
    )
    assert decision.quality_significant is True
    assert decision.promote is True
    assert decision.mean_delta == pytest.approx(0.3)
    assert decision.p_value <= 0.05
    assert decision.canon_regressions == ()


def test_decision_is_deterministic() -> None:
    incumbent, candidate = scores([0.4, 0.5, 0.6, 0.5, 0.4, 0.6]), scores([0.6] * 6)
    first = decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)
    second = decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)
    assert first == second


def test_differing_evaluator_hashes_refuse_comparison() -> None:
    side = scores([0.5] * 6)
    with pytest.raises(IncomparableReportsError):
        decide_promotion(side, side, incumbent_hash=HASH, candidate_hash=OTHER_HASH)


def test_canon_regression_blocks_an_otherwise_significant_win() -> None:
    incumbent = scores([0.5] * 6, canon_ids={0})
    candidate = scores([0.4] + [0.9] * 5, canon_ids={0})  # big mean win, canon q0 regresses
    decision = decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)
    assert decision.quality_significant is True
    assert decision.canon_regressions == ("q0",)
    assert decision.promote is False


def test_non_canon_regression_does_not_block() -> None:
    incumbent = scores([0.5] * 6)
    candidate = scores([0.4] + [0.9] * 5)
    decision = decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)
    assert decision.canon_regressions == ()
    assert decision.promote is True


def test_budget_breach_blocks_an_otherwise_significant_win() -> None:
    config = GateConfig(budgets=EvaluatorBudgets(max_latency_ms=100, max_cost_usd=0.01))
    decision = decide_promotion(
        scores([0.5] * 6),
        scores([0.9] * 6, latency_ms=5_000),  # median latency far over budget
        incumbent_hash=HASH,
        candidate_hash=HASH,
        config=config,
    )
    assert decision.quality_significant is True
    assert decision.budget_latency_pass is False
    assert decision.promote is False


def test_cost_budget_breach_blocks_too() -> None:
    config = GateConfig(budgets=EvaluatorBudgets(max_latency_ms=100_000, max_cost_usd=0.01))
    decision = decide_promotion(
        scores([0.5] * 6),
        scores([0.9] * 6, cost_usd=0.5),
        incumbent_hash=HASH,
        candidate_hash=HASH,
        config=config,
    )
    assert decision.budget_cost_pass is False
    assert decision.promote is False


def test_too_small_a_sample_is_never_significant() -> None:
    decision = decide_promotion(
        scores([0.1] * 3),
        scores([0.9] * 3),  # huge uniform win, but n=3 < min_items=5
        incumbent_hash=HASH,
        candidate_hash=HASH,
    )
    assert decision.quality_significant is False
    assert decision.promote is False
    assert decision.p_value == 1.0
    assert any("min_items" in reason for reason in decision.reasons)


def test_unpaired_sides_raise() -> None:
    incumbent = scores([0.5] * 3)
    candidate = scores([0.5] * 3)
    candidate[0] = candidate[0].model_copy(update={"query_id": "stranger"})
    with pytest.raises(GateError, match="stranger"):
        decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)


def test_duplicate_query_ids_raise() -> None:
    doubled = scores([0.5, 0.5])
    doubled[1] = doubled[1].model_copy(update={"query_id": "q0"})
    with pytest.raises(GateError, match="duplicate"):
        decide_promotion(doubled, doubled, incumbent_hash=HASH, candidate_hash=HASH)


def test_empty_sides_raise() -> None:
    with pytest.raises(GateError, match="empty"):
        decide_promotion([], [], incumbent_hash=HASH, candidate_hash=HASH)


def test_canon_flag_mismatch_raises() -> None:
    incumbent = scores([0.5] * 2, canon_ids={0})
    candidate = scores([0.5] * 2)
    with pytest.raises(GateError, match="canon"):
        decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)


# ── promotion tiers: the diff is classified inside the seal ─────────────────

BASE = make_harness()
KNOB_CANDIDATE = make_harness(
    retrieval={"top_k": 10, "hybrid_alpha": 0.0, "rerank_enabled": False}
)
PROMPT_CANDIDATE = make_harness(
    prompt={
        "system_blocks": ["You are a careful assistant."],
        "answer_rules": ["Answer only from the retrieved data.", "A new rule."],
        "refusal_rules": ["If the data lacks the answer, say you do not know."],
    }
)
MODEL_CANDIDATE = make_harness(
    generation={"provider": "ollama", "model": "llama3.3", "temperature": 0.1}
)


def test_changed_keys_are_computed_from_the_harness_pair() -> None:
    assert harness_changed_keys(BASE, KNOB_CANDIDATE) == ("retrieval.top_k",)
    assert harness_changed_keys(BASE, PROMPT_CANDIDATE) == ("prompt.answer_rules",)
    assert harness_changed_keys(BASE, MODEL_CANDIDATE) == ("generation.model",)
    assert harness_changed_keys(BASE, BASE) == ()
    both = make_harness(
        retrieval={"top_k": 10, "hybrid_alpha": 0.0, "rerank_enabled": False},
        generation={"provider": "groq", "model": "llama3.2", "temperature": 0.1},
    )
    assert harness_changed_keys(BASE, both) == ("generation.provider", "retrieval.top_k")


def test_tier_policy_is_exactly_the_amendment() -> None:
    assert classify_change_tier(("retrieval.top_k",)) == "auto"
    assert classify_change_tier(("generation.temperature", "chunking.size")) == "auto"
    assert classify_change_tier(("prompt.answer_rules",)) == "human"
    assert classify_change_tier(("prompt.system_blocks",)) == "human"
    assert classify_change_tier(("generation.provider",)) == "human"
    assert classify_change_tier(("generation.model",)) == "human"
    assert classify_change_tier(("retrieval.top_k", "prompt.refusal_rules")) == "human"


def test_a_knob_only_win_lands_itself() -> None:
    decision = decide_promotion(
        scores([0.5] * 6),
        scores([0.8] * 6),
        incumbent_hash=HASH,
        candidate_hash=HASH,
        incumbent_harness=BASE,
        candidate_harness=KNOB_CANDIDATE,
    )
    assert decision.promote is True
    assert decision.verdict == "promote"
    assert decision.changed_keys == ("retrieval.top_k",)


def test_a_prompt_change_queues_even_on_a_clear_win() -> None:
    decision = decide_promotion(
        scores([0.5] * 6),
        scores([0.9] * 6),
        incumbent_hash=HASH,
        candidate_hash=HASH,
        incumbent_harness=BASE,
        candidate_harness=PROMPT_CANDIDATE,
    )
    assert decision.promote is True  # the gates passed...
    assert decision.verdict == "queue_for_human"  # ...but a human lands it


def test_a_model_swap_always_queues() -> None:
    decision = decide_promotion(
        scores([0.5] * 6),
        scores([0.9] * 6),
        incumbent_hash=HASH,
        candidate_hash=HASH,
        incumbent_harness=BASE,
        candidate_harness=MODEL_CANDIDATE,
    )
    assert decision.verdict == "queue_for_human"


def test_a_failing_run_rejects_regardless_of_tier() -> None:
    side = scores([0.8] * 6)
    decision = decide_promotion(
        side,
        side,
        incumbent_hash=HASH,
        candidate_hash=HASH,
        incumbent_harness=BASE,
        candidate_harness=KNOB_CANDIDATE,
    )
    assert decision.promote is False
    assert decision.verdict == "reject"


def test_an_identical_candidate_is_refused() -> None:
    with pytest.raises(GateError, match="identical"):
        decide_promotion(
            scores([0.5] * 6),
            scores([0.8] * 6),
            incumbent_hash=HASH,
            candidate_hash=HASH,
            incumbent_harness=BASE,
            candidate_harness=BASE,
        )


def test_supplying_only_one_harness_is_refused() -> None:
    with pytest.raises(GateError, match="both"):
        decide_promotion(
            scores([0.5] * 6),
            scores([0.8] * 6),
            incumbent_hash=HASH,
            candidate_hash=HASH,
            incumbent_harness=BASE,
        )


def test_without_a_diff_the_gate_fails_safe_to_the_queue() -> None:
    """No harness pair -> a passing run may never land itself."""
    decision = decide_promotion(
        scores([0.5] * 6), scores([0.8] * 6), incumbent_hash=HASH, candidate_hash=HASH
    )
    assert decision.promote is True
    assert decision.verdict == "queue_for_human"
    assert decision.changed_keys == ()


# ── the amendment-1 property: environmental noise cannot promote ─────────────


@settings(deadline=None)  # each example runs a full 2000-iteration bootstrap
@given(
    latencies=st.lists(st.integers(min_value=0, max_value=25_000), min_size=8, max_size=8),
    costs=st.lists(st.floats(min_value=0.0, max_value=0.04), min_size=8, max_size=8),
    qualities=st.lists(
        st.floats(min_value=0.0, max_value=1.0), min_size=8, max_size=8, unique=True
    ),
)
def test_latency_and_cost_noise_can_never_produce_significance(
    latencies: list[int], costs: list[float], qualities: list[float]
) -> None:
    """Equal qualities on both sides: no latency/cost pattern may promote."""
    incumbent = scores(qualities)
    candidate = [
        item.model_copy(update={"latency_ms": latency, "cost_usd": cost})
        for item, latency, cost in zip(scores(qualities), latencies, costs, strict=True)
    ]
    decision = decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)
    assert decision.quality_significant is False
    assert decision.promote is False


@settings(deadline=None)  # each example runs a full 2000-iteration bootstrap
@given(
    deltas=st.lists(st.floats(min_value=-0.5, max_value=0.5), min_size=5, max_size=12),
)
def test_promotion_always_implies_a_positive_mean_delta(deltas: list[float]) -> None:
    incumbent = scores([0.5] * len(deltas))
    candidate = scores([min(1.0, max(0.0, 0.5 + delta)) for delta in deltas])
    decision = decide_promotion(incumbent, candidate, incumbent_hash=HASH, candidate_hash=HASH)
    if decision.promote:
        assert decision.mean_delta > 0.0
        assert decision.p_value <= 0.05
