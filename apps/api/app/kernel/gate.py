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

A passing run is not automatically a landing run: the gate also classifies
the harness diff into a promotion tier. Knob-only changes may land themselves
(verdict "promote"); anything touching prompt.* or generation.provider/model
queues for a human (verdict "queue_for_human"). The classification derives
from the Harness objects inside the seal, so the loop can never present a
prompt rewrite as a knob tweak.
"""

import statistics
from collections.abc import Iterator, Mapping, Sequence
from random import Random
from typing import Any, Literal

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
from .types import Harness, QueryResult, Sha256Hex

# The two deterministic checks that measure the environment, not the answer.
BUDGET_CHECK_NAMES = frozenset({"latency_within_budget", "cost_within_budget"})

# A candidate quality strictly below the incumbent's by more than this is a
# regression; anything within it is float noise from the blend arithmetic.
_REGRESSION_EPSILON = 1e-9

# ── promotion tiers ──────────────────────────────────────────────────────────
# The tier policy lives INSIDE the seal: the loop can never reclassify a
# prompt rewrite as a knob tweak, because the classification derives from the
# actual harness diff, computed here from the two Harness objects themselves.
PromotionVerdict = Literal["promote", "queue_for_human", "reject"]

# Changes a human must review before activation, no matter how good the
# arena numbers look: provider/model swaps change the economics and the
# failure modes; prompt rewrites change what the product says.
ALWAYS_HUMAN_KEYS = frozenset({"generation.provider", "generation.model"})
HUMAN_KEY_PREFIXES: tuple[str, ...] = ("prompt.",)


def harness_changed_keys(incumbent: Harness, candidate: Harness) -> tuple[str, ...]:
    """Sorted dotted leaf keys whose values differ between the two harnesses.
    Lists (prompt block/rule tuples) compare whole - any edit marks the key."""

    def walk(old: Any, new: Any, prefix: str) -> Iterator[str]:
        if isinstance(old, dict) and isinstance(new, dict):
            for key in sorted(old.keys() | new.keys()):
                path = f"{prefix}.{key}" if prefix else key
                yield from walk(old.get(key), new.get(key), path)
        elif old != new:
            yield prefix

    return tuple(walk(incumbent.model_dump(), candidate.model_dump(), ""))


def classify_change_tier(changed_keys: Sequence[str]) -> Literal["auto", "human"]:
    """auto: knob-only diffs the gate may land itself. human: anything that
    touches prompt.* or swaps generation.provider/model."""
    for key in changed_keys:
        if key in ALWAYS_HUMAN_KEYS or key.startswith(HUMAN_KEY_PREFIXES):
            return "human"
    return "auto"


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
    """The full audit record of one promotion decision.

    `verdict` is the seal's final word and the only field the loop may act on:
    promote (land it), queue_for_human (park the proposal for review), reject.
    `promote` reports whether every statistical/budget gate passed; a passing
    run still queues when the diff is not knob-only."""

    verdict: PromotionVerdict
    changed_keys: tuple[str, ...]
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
    incumbent_harness: Harness | None = None,
    candidate_harness: Harness | None = None,
) -> GateDecision:
    """Gates first, tier second. The gates (significant quality win, zero canon
    regressions, budget medians) decide pass/fail; the harness diff decides
    whether a pass lands itself or queues for a human. Callers must supply the
    STORED harness pair (what would land in the ledger, not the post-override
    effective pair); without it the gate fails safe - an unclassified change
    is never auto-promoted, only queued."""
    assert_comparable(incumbent_hash, candidate_hash)
    if (incumbent_harness is None) != (candidate_harness is None):
        raise GateError("supply both harnesses for tier classification, or neither")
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

    passed = significant and not canon_regressions and latency_pass and cost_pass

    tier: Literal["auto", "human"]
    if incumbent_harness is not None and candidate_harness is not None:
        changed_keys = harness_changed_keys(incumbent_harness, candidate_harness)
        if not changed_keys:
            raise GateError("candidate harness is identical to the incumbent; nothing to gate")
        tier = classify_change_tier(changed_keys)
        reasons.append(
            f"tier: changed {list(changed_keys)} -> "
            + ("knob-only, may land itself" if tier == "auto" else "needs a human")
        )
    else:
        changed_keys = ()
        tier = "human"  # fail safe: an unclassified change is never landed
        reasons.append("tier: no harness diff supplied - an unclassified change is never landed")

    verdict: PromotionVerdict = (
        "reject" if not passed else ("promote" if tier == "auto" else "queue_for_human")
    )
    return GateDecision(
        verdict=verdict,
        changed_keys=changed_keys,
        promote=passed,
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
