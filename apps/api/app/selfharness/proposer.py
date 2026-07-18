"""The harness proposer: bounded mutations, the inert sidecar as law.

Heuristics turn a mined weakness into raw candidate changes; filter_lawful
then applies harness.inert.json without appeal:

- keys missing from the sidecar's applies_at map are not whitelisted -> reject;
- applies_at == "ingest" keys are temporally inert for a query-replay arena
  (no shadow re-ingestion yet) -> reject;
- inert_keys entries reject their key while inert_when holds ("always", or a
  condition evaluated against the EFFECTIVE harness - the one production
  actually runs after settings overrides).

Every surviving change set is re-validated through the kernel Harness type,
so a proposal can never leave the schema whitelist.
"""

from collections.abc import Callable, Sequence
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.harness.schema import (
    InertKnobs,
    build_harness_schema,
    resolve_key,
)
from app.kernel import Harness
from app.selfharness.miner import MinedWeakness

# Rules the proposer may append; bounded by the schema's per-rule length cap.
GROUNDING_RULE = (
    "Only make claims directly supported by the retrieved data; "
    "if the data is insufficient, say so instead of guessing."
)
CITATION_RULE = (
    "After every factual statement, cite the supporting chunk with its bracketed index like [1]."
)

TOP_K_STEP = 5


class ProposedChange(BaseModel, frozen=True):
    """One dotted-key mutation, with its before/after values snapshotted."""

    key: str = Field(min_length=1)
    before: Any = None
    after: Any = None


class RejectedChange(BaseModel, frozen=True):
    change: ProposedChange
    reason: str


class CandidateProposal(BaseModel, frozen=True):
    changes: tuple[ProposedChange, ...] = Field(min_length=1)
    rationale: str
    candidate: Harness


Heuristics = Callable[[MinedWeakness, Harness], tuple[Sequence[ProposedChange], str]]


def _schema_maximum(dotted_key: str) -> int:
    """Read a numeric cap from the derived whitelist schema, not a literal."""
    maximum = resolve_key(build_harness_schema(), dotted_key)["maximum"]
    return int(maximum)


def _schema_max_items(dotted_key: str) -> int:
    max_items = resolve_key(build_harness_schema(), dotted_key)["maxItems"]
    return int(max_items)


def _append_rule_change(base: Harness, rule: str) -> tuple[ProposedChange, ...]:
    rules = list(base.prompt.answer_rules)
    if rule in rules or len(rules) >= _schema_max_items("prompt.answer_rules"):
        return ()
    return (
        ProposedChange(key="prompt.answer_rules", before=rules, after=[*rules, rule]),
    )


def default_heuristics(
    weakness: MinedWeakness, base: Harness
) -> tuple[Sequence[ProposedChange], str]:
    """v1 playbook: retrieval misses widen top_k; answer-quality weaknesses
    tighten the prompt rules. One targeted change per weakness."""
    count = len(weakness.exemplars)
    if weakness.kind == "retrieval_miss":
        top_k = base.retrieval.top_k
        widened = min(_schema_maximum("retrieval.top_k"), top_k + TOP_K_STEP)
        if widened == top_k:
            return (), ""
        return (
            (ProposedChange(key="retrieval.top_k", before=top_k, after=widened),),
            f"{count} exemplar(s) named a missed source: widen retrieval.top_k "
            f"{top_k} -> {widened} so the evidence can reach the prompt",
        )
    if weakness.kind == "uncited_answer":
        return (
            _append_rule_change(base, CITATION_RULE),
            f"{count} exemplar(s) cited nothing: add an explicit citation rule",
        )
    # wrong_answer and generic thumbs_down both get the grounding rule.
    return (
        _append_rule_change(base, GROUNDING_RULE),
        f"{count} down-rated exemplar(s): add an explicit grounding rule",
    )


def _harness_value(harness: Harness, dotted_key: str) -> Any:
    node: Any = harness.model_dump()
    for part in dotted_key.split("."):
        node = node[part]
    return node


def filter_lawful(
    changes: Sequence[ProposedChange], effective: Harness, knobs: InertKnobs
) -> tuple[list[ProposedChange], list[RejectedChange]]:
    """Apply harness.inert.json as law. Conditions are evaluated against the
    EFFECTIVE harness (settings overrides applied), because that is the
    configuration whose knobs are actually live in production."""
    accepted: list[ProposedChange] = []
    rejected: list[RejectedChange] = []
    for change in changes:
        if change.key not in knobs.applies_at:
            rejected.append(
                RejectedChange(change=change, reason="not a whitelisted harness key")
            )
            continue
        if knobs.applies_at[change.key] == "ingest":
            rejected.append(
                RejectedChange(
                    change=change,
                    reason="applies at ingest time; a query-replay arena can never observe "
                    "it (no shadow re-ingestion yet)",
                )
            )
            continue
        inert_reason = next(
            (
                knob.reason
                for knob in knobs.inert_keys
                if knob.key == change.key
                and (
                    knob.inert_when == "always"
                    or _harness_value(effective, knob.inert_when.key) == knob.inert_when.equals
                )
            ),
            None,
        )
        if inert_reason is not None:
            rejected.append(
                RejectedChange(change=change, reason=f"inert knob: {inert_reason}")
            )
            continue
        accepted.append(change)
    return accepted, rejected


def apply_changes(base: Harness, changes: Sequence[ProposedChange]) -> Harness:
    """Rebuild the harness with the changes applied, re-validated through the
    kernel type so the whitelist (bounds, caps, extra=forbid) always holds."""
    data = base.model_dump()
    for change in changes:
        node: dict[str, Any] = data
        *parents, leaf = change.key.split(".")
        for part in parents:
            node = node[part]
        node[leaf] = change.after
    return Harness.model_validate(data)


def propose(
    weakness: MinedWeakness,
    *,
    base: Harness,
    effective: Harness,
    knobs: InertKnobs,
    heuristics: Heuristics = default_heuristics,
) -> CandidateProposal | None:
    """One lawful candidate, or None when nothing survives the law filter.

    `base` is the stored active harness (what a new version row derives from);
    `effective` is base after settings overrides (what conditions run against).
    """
    raw_changes, rationale = heuristics(weakness, base)
    lawful, _rejected = filter_lawful(raw_changes, effective, knobs)
    if not lawful:
        return None
    try:
        candidate = apply_changes(base, lawful)
    except ValidationError:
        # A heuristic stepped outside the whitelist; that is a proposer bug,
        # but the loop degrades to "no proposal" rather than crashing the run.
        return None
    return CandidateProposal(changes=tuple(lawful), rationale=rationale, candidate=candidate)
