"""The trace miner: turn feedback and trace signals into weakness reports.

Reads the ledger, never document text. Only traces recorded under the CURRENT
active harness version are mined — the loop fixes the configuration that is
running.

External traces (the /traces/ingest wedge) are FUEL here: clusterable query
text plus user feedback, mined exactly like our own rows. They classify only
through feedback, though — the uncited-answer check is our pipeline's
citation contract, not a promise foreign agents ever made. What external
traces are NOT is evidence: the arena's shadow-sampler (loop.exemplar_replays)
never selects them for replay, because an incumbent replay of a foreign
prompt cannot reproduce its stored hash.

Snapshot doctrine: exemplars copy query text and answer summaries out of the
trace rows. Trace ids ride along as debugging breadcrumbs only; the retention
sweep may delete the traces without harming a report.
"""

import uuid
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.kernel import fence_untrusted
from app.models import Trace, TraceFeedback, TraceSource, WeaknessKind, WeaknessReport, Workspace

# Enough exemplars to pair with the golden set in the arena without letting
# one weakness kind dominate the replay budget.
MAX_EXEMPLARS = 8
# Answer snapshots are summaries, not archives.
MAX_ANSWER_SUMMARY_CHARS = 500
# Newest-first window of traces considered per mining pass.
MINE_TRACE_LIMIT = 200

# Most-specific first: a down-vote naming a missed source indicts retrieval;
# one carrying a correction indicts the answer; a bare down-vote is generic.
_KIND_PRIORITY: tuple[WeaknessKind, ...] = (
    "retrieval_miss",
    "wrong_answer",
    "uncited_answer",
    "thumbs_down",
)

_KIND_SUMMARIES: dict[WeaknessKind, str] = {
    "retrieval_miss": "down-rated answers where the user named a missed source",
    "wrong_answer": "down-rated answers the user corrected",
    "uncited_answer": "answers that cited nothing from the retrieved data",
    "thumbs_down": "down-rated answers with no further detail",
}


class WeaknessExemplar(BaseModel, frozen=True):
    """A snapshot of one weak trace. trace_id is a breadcrumb, not a reference.

    `source` decides replayability downstream: pipeline exemplars may enter
    the arena; external ones are fuel only (pre-0009 rows default pipeline)."""

    trace_id: uuid.UUID
    query_text: str
    answer_summary: str
    prompt_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: TraceSource = "pipeline"
    rating: Literal["up", "down"] | None = None
    correction: str | None = None
    missed_source: str | None = None


class MinedWeakness(BaseModel, frozen=True):
    kind: WeaknessKind
    summary: str
    exemplars: tuple[WeaknessExemplar, ...] = Field(min_length=1)


def classify_trace(trace: Trace, down: TraceFeedback | None) -> WeaknessKind | None:
    """Most-specific signal wins; a healthy trace classifies as None.

    External traces classify through FEEDBACK only: the uncited-answer check
    is our pipeline's citation contract, which foreign agents never signed."""
    if down is not None:
        if down.missed_source:
            return "retrieval_miss"
        if down.correction:
            return "wrong_answer"
    if trace.source == "pipeline" and not trace.citations:
        return "uncited_answer"
    if down is not None:
        return "thumbs_down"
    return None


def _exemplar(trace: Trace, down: TraceFeedback | None) -> WeaknessExemplar:
    return WeaknessExemplar(
        trace_id=trace.id,
        query_text=trace.raw_query,
        answer_summary=trace.answer[:MAX_ANSWER_SUMMARY_CHARS],
        prompt_hash=trace.prompt_hash,
        source="external" if trace.source == "external" else "pipeline",
        rating="down" if down is not None else None,
        correction=down.correction if down is not None else None,
        missed_source=down.missed_source if down is not None else None,
    )


def _summarize(
    kind: WeaknessKind, harness_version: int, exemplars: Sequence[WeaknessExemplar]
) -> str:
    """The weakness summary embeds a representative query VERBATIM — which is
    untrusted (external exemplars are foreign agents' text). It is fenced
    through the kernel's one fencing primitive, exactly like retrieved chunks
    in build_prompt, so a post-v1 LLM-backed proposer reading these summaries
    inherits the injection invariant for free. A forged fence sentinel in the
    text can never break out of the fence."""
    head = f"{len(exemplars)} trace(s) under harness v{harness_version}: {_KIND_SUMMARIES[kind]}"
    if not exemplars:
        return head
    sample = exemplars[0].query_text[:MAX_ANSWER_SUMMARY_CHARS]
    return f"{head}. Representative query:\n{fence_untrusted(sample)}"


async def mine_weaknesses(
    session: AsyncSession, workspace: Workspace, harness_version: int
) -> list[MinedWeakness]:
    """Weaknesses of the active harness, strongest evidence (most exemplars)
    first; ties broken by signal specificity. Deterministic for a given ledger."""
    traces = (
        (
            await session.execute(
                select(Trace)
                .where(
                    Trace.workspace_id == workspace.id,
                    Trace.harness_version == harness_version,
                    # External traces are deliberately IN: minable fuel. The
                    # replay exclusion happens at the shadow-sampler, not here.
                )
                .order_by(Trace.created_at.desc(), Trace.id)
                .limit(MINE_TRACE_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    if not traces:
        return []
    down_rows = (
        (
            await session.execute(
                select(TraceFeedback).where(
                    TraceFeedback.trace_id.in_([t.id for t in traces]),
                    TraceFeedback.rating == "down",
                )
            )
        )
        .scalars()
        .all()
    )
    down_by_trace: dict[uuid.UUID, TraceFeedback] = {}
    for row in down_rows:
        # One down-vote is enough evidence; prefer the most detailed one.
        current = down_by_trace.get(row.trace_id)
        if current is None or (row.missed_source or row.correction):
            down_by_trace[row.trace_id] = row

    grouped: dict[WeaknessKind, list[WeaknessExemplar]] = {}
    for trace in traces:
        down = down_by_trace.get(trace.id)
        kind = classify_trace(trace, down)
        if kind is not None:
            grouped.setdefault(kind, []).append(_exemplar(trace, down))

    mined = [
        MinedWeakness(
            kind=kind,
            summary=_summarize(kind, harness_version, exemplars[:MAX_EXEMPLARS]),
            exemplars=tuple(exemplars[:MAX_EXEMPLARS]),
        )
        for kind, exemplars in grouped.items()
    ]
    mined.sort(key=lambda w: (-len(w.exemplars), _KIND_PRIORITY.index(w.kind)))
    return mined


async def persist_weakness_report(
    session: AsyncSession, workspace: Workspace, harness_version: int, mined: MinedWeakness
) -> WeaknessReport:
    report = WeaknessReport(
        workspace_id=workspace.id,
        harness_version=harness_version,
        kind=mined.kind,
        summary=mined.summary,
        exemplars=[exemplar.model_dump(mode="json") for exemplar in mined.exemplars],
    )
    session.add(report)
    await session.flush()
    return report
