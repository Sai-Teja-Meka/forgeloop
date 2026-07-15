"""The promotion gate: paired significance on QUALITY, budgets gated separately.

The arena's decision rule lives inside the seal, next to the evaluator that
feeds it. Two invariants are load-bearing:

1. The paired bootstrap runs on quality components ONLY. Latency and cost are
   never inputs to the resampled statistic, so environmental noise (a busy
   machine, a slow provider) can never manufacture a significant result. They
   are separate pass/fail budget gates, measured by the arena after warm-up.
2. Both sides must carry the identical evaluator_config_hash — enforced with
   assert_comparable before any number is compared. Different judges never
   race each other.

GateConfig is kernel-owned: not harness keys, not environment. The loop must
never be able to loosen its own promotion bar.
"""

import statistics
from collections.abc import Mapping, Sequence
from random import Random

from pydantic import BaseModel, Field

from .errors import GateError
from .evaluator import (
    DEFAULT_BUDGETS,
    EvaluatorBudgets,
    EvaluatorConfig,
    EvaluatorWeights,
    GoldenSpec,
    assert_comparable,
    deterministic_checks,
    judge_item,
)
from .ports import ChatProvider
from .types import QueryResult, Sha256Hex

# The two deterministic checks that measure the environment, not the answer.
BUDGET_CHECK_NAMES = frozenset({"latency_within_budget", "cost_within_budget"})

# A candidate quality strictly below the incumbent's by more than this is a
# regression; anything within it is float noise from the blend arithmetic.
_REGRESSION_EPSILON = 1e-9


def quality_checks(checks: Mapping[str, bool]) -> dict[str, bool]:
    """Strip the budget checks so only answer-quality signals remain."""
    quality = {name: passed for name, passed in checks.items() if name not in BUDGET_CHECK_NAMES}
    if not quality:
        raise GateError("no quality checks remain after removing budget checks")
    return quality


def _blend(deterministic_score: float, judge_score: float, weights: EvaluatorWeights) -> float:
    return (weights.deterministic * deterministic_score + weights.judge * judge_score) / (
        weights.deterministic + weights.judge
    )


class QualityEval(BaseModel, frozen=True):
    """Quality-only measurement of one replayed query: what the bootstrap sees."""

    quality: float = Field(ge=0.0, le=1.0)
    checks: dict[str, bool]
    judge_score: float = Field(ge=0.0, le=1.0)
    judge_reasons: tuple[str, ...]


async def score_quality(
    spec: GoldenSpec,
    result: QueryResult,
    *,
    judge: ChatProvider,
    config: EvaluatorConfig,
    rubric: str,
) -> QualityEval:
    """Deterministic checks (budget checks stripped) blended with the judge.

    The arena calls this per replay; latency/cost stay on the QueryResult and
    reach the gate only as separate budget measurements.
    """
    checks = quality_checks(deterministic_checks(spec, result, config))
    judge_score, judge_reasons = await judge_item(
        judge, config, rubric, spec, result.cited.answer.text
    )
    deterministic_score = sum(checks.values()) / len(checks)
    return QualityEval(
        quality=_blend(deterministic_score, judge_score, config.weights),
        checks=checks,
        judge_score=judge_score,
        judge_reasons=judge_reasons,
    )


class ArenaItemScore(BaseModel, frozen=True):
    """One replayed query on one side. `quality` is the bootstrap's only input;
    latency/cost ride along solely for the separate budget gates."""

    query_id: str = Field(min_length=1)
    quality: float = Field(ge=0.0, le=1.0)
    canon: bool = False
    latency_ms: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)


class GateConfig(BaseModel, frozen=True, extra="forbid"):
    """Kernel-owned promotion thresholds. Never harness keys, never env."""

    alpha: float = Field(default=0.05, gt=0.0, lt=1.0)
    bootstrap_iterations: int = Field(default=2000, ge=100, le=100_000)
    # Below this many paired replays a bootstrap is theater; refuse significance.
    min_items: int = Field(default=5, ge=2)
    # The candidate must beat the incumbent by strictly more than this.
    min_mean_delta: float = Field(default=0.0, ge=0.0)
    # Fixed seed: the same arena scores always yield the same decision.
    seed: int = 7
    budgets: EvaluatorBudgets = DEFAULT_BUDGETS


DEFAULT_GATE = GateConfig()


class GateDecision(BaseModel, frozen=True):
    """The full audit record of one promotion decision."""

    promote: bool
    evaluator_config_hash: Sha256Hex
    item_count: int
    incumbent_mean_quality: float
    candidate_mean_quality: float
    mean_delta: float
    p_value: float = Field(ge=0.0, le=1.0)
    quality_significant: bool
    canon_regressions: tuple[str, ...]
    candidate_median_latency_ms: float
    candidate_median_cost_usd: float
    budget_latency_pass: bool
    budget_cost_pass: bool
    reasons: tuple[str, ...]


def paired_bootstrap_p_value(deltas: Sequence[float], *, iterations: int, seed: int) -> float:
    """One-sided paired bootstrap: H1 is mean(delta) > 0.

    Resamples the per-query quality deltas with replacement; p is the add-one
    smoothed share of resampled means at or below zero. Seeded, hence pure.
    """
    if not deltas:
        raise GateError("cannot bootstrap zero deltas")
    rng = Random(seed)
    n = len(deltas)
    at_most_zero = 0
    for _ in range(iterations):
        resampled_mean = sum(deltas[rng.randrange(n)] for _ in range(n)) / n
        if resampled_mean <= 0.0:
            at_most_zero += 1
    return (at_most_zero + 1) / (iterations + 1)


def _pair(
    incumbent: Sequence[ArenaItemScore], candidate: Sequence[ArenaItemScore]
) -> list[tuple[ArenaItemScore, ArenaItemScore]]:
    """Match sides by query_id; anything unpaired or duplicated is a hard error."""
    by_id_incumbent = {item.query_id: item for item in incumbent}
    by_id_candidate = {item.query_id: item for item in candidate}
    if len(by_id_incumbent) != len(incumbent) or len(by_id_candidate) != len(candidate):
        raise GateError("duplicate query_id within one arena side")
    if not by_id_incumbent:
        raise GateError("cannot gate an empty arena run")
    if by_id_incumbent.keys() != by_id_candidate.keys():
        unpaired = sorted(by_id_incumbent.keys() ^ by_id_candidate.keys())
        raise GateError(f"arena sides are not paired; unmatched query_ids: {unpaired}")
    pairs = [(by_id_incumbent[key], by_id_candidate[key]) for key in sorted(by_id_incumbent)]
    for old, new in pairs:
        if old.canon != new.canon:
            raise GateError(f"canon flag mismatch for query_id {old.query_id!r}")
    return pairs


def decide_promotion(
    incumbent: Sequence[ArenaItemScore],
    candidate: Sequence[ArenaItemScore],
    *,
    incumbent_hash: str,
    candidate_hash: str,
    config: GateConfig = DEFAULT_GATE,
) -> GateDecision:
    """Promote only when quality improves significantly, no canon item regresses,
    and the candidate's (post-warm-up) medians respect the kernel budgets."""
    assert_comparable(incumbent_hash, candidate_hash)
    pairs = _pair(incumbent, candidate)
    n = len(pairs)

    deltas = [new.quality - old.quality for old, new in pairs]
    incumbent_mean = sum(old.quality for old, _ in pairs) / n
    candidate_mean = sum(new.quality for _, new in pairs) / n
    mean_delta = candidate_mean - incumbent_mean

    reasons: list[str] = []
    if n < config.min_items:
        p_value = 1.0
        significant = False
        reasons.append(
            f"sample: n={n} < min_items={config.min_items} - too few paired replays "
            "to trust a bootstrap"
        )
    else:
        p_value = paired_bootstrap_p_value(
            deltas, iterations=config.bootstrap_iterations, seed=config.seed
        )
        significant = p_value <= config.alpha and mean_delta > config.min_mean_delta
        reasons.append(
            f"quality: mean delta {mean_delta:+.4f}, p={p_value:.4f} "
            f"(alpha={config.alpha}) -> {'significant' if significant else 'not significant'}"
        )

    canon_regressions = tuple(
        sorted(
            old.query_id
            for old, new in pairs
            if old.canon and new.quality < old.quality - _REGRESSION_EPSILON
        )
    )
    if canon_regressions:
        reasons.append(f"canon: {len(canon_regressions)} regression(s): {canon_regressions}")
    else:
        reasons.append("canon: zero regressions")

    # Budgets: separate pass/fail gates, never bootstrap inputs. Medians of the
    # measured (post-warm-up) replays resist a single environmental spike.
    median_latency = float(statistics.median(new.latency_ms for _, new in pairs))
    median_cost = float(statistics.median(new.cost_usd for _, new in pairs))
    latency_pass = median_latency <= config.budgets.max_latency_ms
    cost_pass = median_cost <= config.budgets.max_cost_usd
    reasons.append(
        f"latency: candidate median {median_latency:.0f}ms vs budget "
        f"{config.budgets.max_latency_ms}ms -> {'pass' if latency_pass else 'FAIL'}"
    )
    reasons.append(
        f"cost: candidate median ${median_cost:.5f} vs budget "
        f"${config.budgets.max_cost_usd} -> {'pass' if cost_pass else 'FAIL'}"
    )

    return GateDecision(
        promote=significant and not canon_regressions and latency_pass and cost_pass,
        evaluator_config_hash=incumbent_hash,
        item_count=n,
        incumbent_mean_quality=incumbent_mean,
        candidate_mean_quality=candidate_mean,
        mean_delta=mean_delta,
        p_value=p_value,
        quality_significant=significant,
        canon_regressions=canon_regressions,
        candidate_median_latency_ms=median_latency,
        candidate_median_cost_usd=median_cost,
        budget_latency_pass=latency_pass,
        budget_cost_pass=cost_pass,
        reasons=tuple(reasons),
    )
