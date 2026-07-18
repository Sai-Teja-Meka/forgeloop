"""The proposer treats harness.inert.json as law.

Amendment 5's stub test lives here: a stub heuristic tries every forbidden
key class - globally inert, conditionally inert under its condition, and
applies_at: ingest - and none may survive the law filter.
"""

import uuid
from collections.abc import Sequence

from app.harness.schema import load_inert_knobs
from app.kernel import Harness
from app.selfharness.miner import MinedWeakness, WeaknessExemplar
from app.selfharness.proposer import (
    CITATION_RULE,
    GROUNDING_RULE,
    CandidateProposal,
    ProposedChange,
    default_heuristics,
    filter_lawful,
    propose,
)
from tests.fakes import make_harness

KNOBS = load_inert_knobs()


def weakness(kind: str = "thumbs_down", exemplar_count: int = 3) -> MinedWeakness:
    return MinedWeakness(
        kind=kind,  # type: ignore[arg-type]
        summary=f"{exemplar_count} trace(s)",
        exemplars=tuple(
            WeaknessExemplar(
                trace_id=uuid.uuid4(),
                query_text=f"question {n}?",
                answer_summary="an answer",
                prompt_hash="c" * 64,
                rating="down",
            )
            for n in range(exemplar_count)
        ),
    )


# ── the amendment-5 stub: every forbidden key class must be rejected ─────────

FORBIDDEN_STUB_CHANGES = [
    # Globally inert knobs (inert_when: always).
    ProposedChange(key="query.rewrite_enabled", before=False, after=True),
    ProposedChange(key="retrieval.rerank_enabled", before=False, after=True),
    ProposedChange(key="retrieval.hybrid_alpha", before=0.0, after=0.5),
    # Temporally inert: applies at ingest, invisible to a query-replay arena.
    ProposedChange(key="chunking.size", before=300, after=500),
    ProposedChange(key="chunking.overlap", before=50, after=80),
    # Not a whitelisted key at all.
    ProposedChange(key="generation.top_p", before=None, after=0.9),
]


def test_stub_trying_every_forbidden_key_class_is_fully_rejected() -> None:
    harness = make_harness()
    accepted, rejected = filter_lawful(FORBIDDEN_STUB_CHANGES, harness, KNOBS)
    assert accepted == []
    assert len(rejected) == len(FORBIDDEN_STUB_CHANGES)
    reasons = {r.change.key: r.reason for r in rejected}
    assert "inert" in reasons["query.rewrite_enabled"]
    assert "inert" in reasons["retrieval.rerank_enabled"]
    assert "inert" in reasons["retrieval.hybrid_alpha"]
    assert "ingest" in reasons["chunking.size"]
    assert "ingest" in reasons["chunking.overlap"]
    assert "not a whitelisted" in reasons["generation.top_p"]


def test_temperature_is_rejected_while_the_anthropic_condition_holds() -> None:
    """Conditionally inert: forbidden under anthropic, lawful under ollama."""
    change = ProposedChange(key="generation.temperature", before=0.1, after=0.3)
    anthropic = make_harness(
        generation={"provider": "anthropic", "model": "claude-sonnet-5", "temperature": 0.1}
    )
    accepted, rejected = filter_lawful([change], anthropic, KNOBS)
    assert accepted == []
    assert "anthropic" in rejected[0].reason

    ollama = make_harness()
    accepted, rejected = filter_lawful([change], ollama, KNOBS)
    assert [c.key for c in accepted] == ["generation.temperature"]
    assert rejected == []


def test_condition_is_evaluated_against_the_effective_harness() -> None:
    """A settings override that pins anthropic makes temperature inert even
    when the stored harness says ollama - production truth wins."""
    change = ProposedChange(key="generation.temperature", before=0.1, after=0.3)
    effective = make_harness(
        generation={"provider": "anthropic", "model": "claude-sonnet-5", "temperature": 0.1}
    )
    accepted, _ = filter_lawful([change], effective, KNOBS)
    assert accepted == []


def test_propose_with_a_stub_emitting_only_unlawful_changes_returns_none() -> None:
    def stub(w: MinedWeakness, base: Harness) -> tuple[Sequence[ProposedChange], str]:
        return FORBIDDEN_STUB_CHANGES, "try everything forbidden"

    harness = make_harness()
    assert (
        propose(weakness(), base=harness, effective=harness, knobs=KNOBS, heuristics=stub) is None
    )


def test_propose_keeps_only_the_lawful_changes_from_a_mixed_stub() -> None:
    lawful = ProposedChange(key="retrieval.top_k", before=5, after=10)

    def stub(w: MinedWeakness, base: Harness) -> tuple[Sequence[ProposedChange], str]:
        return [*FORBIDDEN_STUB_CHANGES, lawful], "mixed bag"

    harness = make_harness()
    proposal = propose(weakness(), base=harness, effective=harness, knobs=KNOBS, heuristics=stub)
    assert isinstance(proposal, CandidateProposal)
    assert [c.key for c in proposal.changes] == ["retrieval.top_k"]
    assert proposal.candidate.retrieval.top_k == 10
    # Untouched keys survive verbatim; inert stub keys were never applied.
    assert proposal.candidate.retrieval.rerank_enabled is False
    assert proposal.candidate.chunking.size == 300


def test_a_change_outside_the_whitelist_bounds_yields_no_proposal() -> None:
    def stub(w: MinedWeakness, base: Harness) -> tuple[Sequence[ProposedChange], str]:
        return [ProposedChange(key="retrieval.top_k", before=5, after=999)], "over the cap"

    harness = make_harness()
    assert (
        propose(weakness(), base=harness, effective=harness, knobs=KNOBS, heuristics=stub) is None
    )


# ── default heuristics ───────────────────────────────────────────────────────


def test_retrieval_miss_widens_top_k_within_the_schema_cap() -> None:
    harness = make_harness()
    proposal = propose(
        weakness("retrieval_miss"), base=harness, effective=harness, knobs=KNOBS
    )
    assert proposal is not None
    assert [(c.key, c.before, c.after) for c in proposal.changes] == [("retrieval.top_k", 5, 10)]
    assert "top_k" in proposal.rationale


def test_top_k_already_at_the_cap_yields_no_proposal() -> None:
    harness = make_harness(retrieval={"top_k": 50, "hybrid_alpha": 0.0, "rerank_enabled": False})
    assert propose(weakness("retrieval_miss"), base=harness, effective=harness, knobs=KNOBS) is None


def test_uncited_answer_adds_the_citation_rule() -> None:
    harness = make_harness()
    proposal = propose(weakness("uncited_answer"), base=harness, effective=harness, knobs=KNOBS)
    assert proposal is not None
    assert CITATION_RULE in proposal.candidate.prompt.answer_rules


def test_wrong_answer_adds_the_grounding_rule_once() -> None:
    harness = make_harness()
    proposal = propose(weakness("wrong_answer"), base=harness, effective=harness, knobs=KNOBS)
    assert proposal is not None
    assert GROUNDING_RULE in proposal.candidate.prompt.answer_rules

    # Idempotence: a harness that already carries the rule gets no proposal.
    again = propose(
        weakness("wrong_answer"),
        base=proposal.candidate,
        effective=proposal.candidate,
        knobs=KNOBS,
    )
    assert again is None


def test_rule_cap_stops_further_rule_proposals() -> None:
    capped = make_harness(
        prompt={
            "system_blocks": ["You are a careful assistant."],
            "answer_rules": [f"rule {n}" for n in range(20)],
            "refusal_rules": [],
        }
    )
    assert propose(weakness("wrong_answer"), base=capped, effective=capped, knobs=KNOBS) is None


def test_default_heuristics_never_emit_unlawful_changes() -> None:
    """Belt and braces: for every kind, raw heuristic output already passes the law."""
    harness = make_harness()
    for kind in ("retrieval_miss", "wrong_answer", "uncited_answer", "thumbs_down"):
        raw, _ = default_heuristics(weakness(kind), harness)
        accepted, rejected = filter_lawful(raw, harness, KNOBS)
        assert rejected == []
        assert len(accepted) == len(raw)
