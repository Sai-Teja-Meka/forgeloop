"""The sealed evaluator: deterministic checks first, pinned LLM judge second.

Everything the self-improvement loop will ever be measured by lives here,
inside the seal. The rubric at rubrics/judge_v1.txt is pinned by sha256 in
tests/test_rubric_pin.py — editing it fails the suite until a human updates
the pin. Every outcome embeds evaluator_config_hash; outcomes with different
hashes are never comparable (assert_comparable enforces this in code).
"""

import hashlib
import json
import uuid
from collections.abc import Sequence
from difflib import SequenceMatcher
from importlib.resources import files
from typing import Any

from pydantic import BaseModel, Field, model_validator

from .errors import EvaluatorError, IncomparableReportsError, JudgeParseError
from .generate import generate
from .pipeline import answer_question
from .ports import ChatProvider, Embedder, VectorSearch
from .types import GenerationConfig, Harness, Prompt, ProviderName, QueryResult, Sha256Hex

RUBRIC_RESOURCE = "rubrics/judge_v1.txt"


def load_rubric() -> str:
    """The pinned judge rubric, read as kernel package data (not env, not cwd)."""
    return files("app.kernel").joinpath(RUBRIC_RESOURCE).read_text(encoding="utf-8")


class EvaluatorWeights(BaseModel, frozen=True, extra="forbid"):
    """Blend weights for the overall score. Kernel-owned — never harness keys,
    or the loop could propose down-weighting the judge that grades it."""

    deterministic: float = Field(ge=0.0)
    judge: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _some_weight(self) -> "EvaluatorWeights":
        if self.deterministic + self.judge <= 0.0:
            raise ValueError("at least one evaluator weight must be positive")
        return self


class EvaluatorBudgets(BaseModel, frozen=True, extra="forbid"):
    """Per-item ceilings. Kernel-owned for the same reason as the weights:
    a harness must never be able to raise its own budget."""

    max_latency_ms: int = Field(ge=1)
    max_cost_usd: float = Field(gt=0.0)


DEFAULT_WEIGHTS = EvaluatorWeights(deterministic=0.5, judge=0.5)
DEFAULT_BUDGETS = EvaluatorBudgets(max_latency_ms=30_000, max_cost_usd=0.05)


class EvaluatorConfig(BaseModel, frozen=True, extra="forbid"):
    """Everything that determines a score. All of it feeds the config hash, so
    two outcomes are comparable only if every field here matched exactly."""

    judge_provider: ProviderName
    judge_model: str = Field(min_length=1, max_length=100)
    weights: EvaluatorWeights = DEFAULT_WEIGHTS
    budgets: EvaluatorBudgets = DEFAULT_BUDGETS
    fact_match_threshold: float = Field(default=0.8, gt=0.0, le=1.0)


def evaluator_config_hash(config: EvaluatorConfig, rubric: str) -> str:
    """sha256 over the rubric text and the full evaluator config, canonically
    serialized. Any change to either yields a different hash."""
    payload = json.dumps(
        {"rubric": rubric, "config": config.model_dump()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def assert_comparable(hash_a: str, hash_b: str) -> None:
    """Refuse to let differently-configured evaluations be compared."""
    if hash_a != hash_b:
        raise IncomparableReportsError(
            f"evaluator config hashes differ ({hash_a[:12]}… vs {hash_b[:12]}…): "
            "these reports were produced by different judges and must never be compared"
        )


class GoldenSpec(BaseModel, frozen=True):
    """One golden item, kernel-shaped: content only, no persistence concerns."""

    item_id: uuid.UUID
    question: str = Field(min_length=1)
    expected_facts: tuple[str, ...] = ()
    required_citation_doc_ids: tuple[uuid.UUID, ...] = ()
    forbidden_claims: tuple[str, ...] = ()
    canon: bool = False


class ItemEval(BaseModel, frozen=True):
    """Everything one golden item's evaluation produced."""

    item_id: uuid.UUID
    question: str
    canon: bool
    checks: dict[str, bool]
    deterministic_score: float
    judge_score: float
    judge_reasons: tuple[str, ...]
    item_score: float
    latency_ms: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)


class EvalOutcome(BaseModel, frozen=True):
    """A full evaluation run, hash-stamped for comparability enforcement."""

    evaluator_config_hash: Sha256Hex
    overall_score: float
    items: tuple[ItemEval, ...]


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def fact_present(text: str, fact: str, threshold: float) -> bool:
    """Lexical-then-fuzzy entailment check, fully deterministic.

    Exact (normalized) substring wins outright; otherwise the fact is fuzzy-
    matched against every same-word-count window of the text with difflib,
    and against the whole text when the fact is the longer of the two.
    """
    t, f = _normalize(text), _normalize(fact)
    if f in t:
        return True
    if len(f) >= len(t):
        return SequenceMatcher(None, f, t).ratio() >= threshold
    words_t, words_f = t.split(), f.split()
    n = len(words_f)
    best = 0.0
    for i in range(len(words_t) - n + 1):
        window = " ".join(words_t[i : i + n])
        best = max(best, SequenceMatcher(None, f, window).ratio())
    return best >= threshold


def deterministic_checks(
    spec: GoldenSpec, result: QueryResult, config: EvaluatorConfig
) -> dict[str, bool]:
    """The checks that need no judgment. Conditional checks appear only when
    the spec declares something to check, so absent lists never pad the score."""
    answer = result.cited.answer
    retrieved_ids = {c.chunk_id for c in result.chunks}
    cited_ids = {c.chunk_id for c in result.cited.citations}
    cited_doc_ids = {c.document_id for c in result.chunks if c.chunk_id in cited_ids}
    checks: dict[str, bool] = {
        "citations_present": len(result.cited.citations) > 0,
        "citations_resolve": cited_ids <= retrieved_ids,
        "latency_within_budget": answer.usage.latency_ms <= config.budgets.max_latency_ms,
        "cost_within_budget": answer.usage.cost_usd <= config.budgets.max_cost_usd,
    }
    if spec.required_citation_doc_ids:
        checks["required_docs_cited"] = set(spec.required_citation_doc_ids) <= cited_doc_ids
    if spec.expected_facts:
        checks["expected_facts_present"] = all(
            fact_present(answer.text, fact, config.fact_match_threshold)
            for fact in spec.expected_facts
        )
    if spec.forbidden_claims:
        checks["forbidden_claims_absent"] = not any(
            fact_present(answer.text, claim, config.fact_match_threshold)
            for claim in spec.forbidden_claims
        )
    return checks


def _parse_judge(text: str) -> tuple[float, tuple[str, ...]]:
    """Extract {"score": float, "reasons": [str]} from the judge's reply.

    Tolerates surrounding prose/code fences (first '{' to last '}') but nothing
    else: a malformed verdict raises rather than silently scoring, because a
    silently-invented score would poison every comparison built on it.
    """
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise JudgeParseError(f"judge reply contains no JSON object: {text[:200]!r}")
    try:
        data: Any = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise JudgeParseError(f"judge reply is not valid JSON: {text[:200]!r}") from exc
    if not isinstance(data, dict):
        raise JudgeParseError(f"judge reply is not a JSON object: {text[:200]!r}")
    score = data.get("score")
    reasons = data.get("reasons", [])
    if isinstance(score, bool) or not isinstance(score, int | float) or not 0.0 <= score <= 1.0:
        raise JudgeParseError(f"judge score must be a number in [0, 1], got {score!r}")
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        raise JudgeParseError(f"judge reasons must be a list of strings, got {reasons!r}")
    return float(score), tuple(reasons)


async def judge_item(
    judge: ChatProvider,
    config: EvaluatorConfig,
    rubric: str,
    spec: GoldenSpec,
    answer_text: str,
) -> tuple[float, tuple[str, ...]]:
    """One judge call: pinned rubric as system, graded material as quoted data,
    temperature pinned to 0."""
    material = json.dumps(
        {
            "question": spec.question,
            "expected_facts": list(spec.expected_facts),
            "forbidden_claims": list(spec.forbidden_claims),
            "answer": answer_text,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    generation = GenerationConfig(
        provider=config.judge_provider, model=config.judge_model, temperature=0.0
    )
    verdict = await generate(judge, Prompt(system=rubric, user=material), generation)
    return _parse_judge(verdict.text)


async def evaluate_golden_set(
    specs: Sequence[GoldenSpec],
    workspace_id: uuid.UUID,
    harness: Harness,
    *,
    embedder: Embedder,
    search: VectorSearch,
    provider: ChatProvider,
    judge: ChatProvider,
    config: EvaluatorConfig,
    rubric: str,
) -> EvalOutcome:
    """Run every golden item through the pipeline, check, judge, and blend.

    Per-item score = weighted blend of the deterministic pass-fraction and the
    judge score; overall = mean of item scores. The outcome embeds the config
    hash so it can only ever be compared against identically-configured runs.
    """
    if not specs:
        raise EvaluatorError("cannot evaluate an empty golden set")
    weights = config.weights
    total_weight = weights.deterministic + weights.judge
    items: list[ItemEval] = []
    for spec in specs:
        result = await answer_question(
            spec.question,
            workspace_id,
            harness,
            embedder=embedder,
            search=search,
            provider=provider,
        )
        checks = deterministic_checks(spec, result, config)
        deterministic_score = sum(checks.values()) / len(checks)
        answer = result.cited.answer
        judge_score, judge_reasons = await judge_item(judge, config, rubric, spec, answer.text)
        item_score = (
            weights.deterministic * deterministic_score + weights.judge * judge_score
        ) / total_weight
        items.append(
            ItemEval(
                item_id=spec.item_id,
                question=spec.question,
                canon=spec.canon,
                checks=checks,
                deterministic_score=deterministic_score,
                judge_score=judge_score,
                judge_reasons=judge_reasons,
                item_score=item_score,
                latency_ms=answer.usage.latency_ms,
                cost_usd=answer.usage.cost_usd,
            )
        )
    return EvalOutcome(
        evaluator_config_hash=evaluator_config_hash(config, rubric),
        overall_score=sum(item.item_score for item in items) / len(items),
        items=tuple(items),
    )
