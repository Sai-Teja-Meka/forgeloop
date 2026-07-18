"""One end-to-end pass of the self-improvement loop.

mine -> propose -> arena -> gate -> (promote | reject), with every stage's
artifact persisted and the run row walked through its statuses so pollers can
watch. Runs over injected ports: the worker supplies real adapters, tests
supply fakes.

Both arena sides go through apply_settings_overrides - the exact path
production queries use - so the loop measures what users actually run.
Promotion is create_version(created_by="loop") + activate: version rows stay
immutable and rollback remains one pointer move.
"""

import uuid
from collections.abc import Callable, Sequence

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.vector_search import PgVectorSearch
from app.harness.schema import load_inert_knobs
from app.harness.service import (
    activate_version,
    apply_settings_overrides,
    create_version,
    dump_harness,
    load_active_harness,
)
from app.kernel import (
    ChatProvider,
    Embedder,
    EvaluatorConfig,
    GoldenSpec,
    ProviderName,
    load_rubric,
)
from app.models import GoldenItem, HarnessProposal, LoopRun, Workspace
from app.selfharness.arena import ArenaFidelityError, ReplaySpec, run_arena
from app.selfharness.miner import WeaknessExemplar, mine_weaknesses, persist_weakness_report
from app.selfharness.proposer import propose
from app.settings import get_settings

log = structlog.get_logger()

ProviderFactory = Callable[[ProviderName], ChatProvider]


def exemplar_replays(exemplars: Sequence[WeaknessExemplar]) -> list[ReplaySpec]:
    """The shadow-sampler's exemplar half: PIPELINE traces only.

    External traces are fuel (minable), never evidence (replayable): an
    incumbent replay of a foreign agent's prompt cannot reproduce its stored
    hash, so selecting one would abort every arena run by construction.
    """
    return [
        ReplaySpec(
            query_id=f"trace:{exemplar.trace_id}",
            spec=GoldenSpec(item_id=exemplar.trace_id, question=exemplar.query_text),
            trace_prompt_hash=exemplar.prompt_hash,
        )
        for exemplar in exemplars
        if exemplar.source == "pipeline"
    ]


def _golden_replay(item: GoldenItem) -> ReplaySpec:
    return ReplaySpec(
        query_id=f"golden:{item.id}",
        spec=GoldenSpec(
            item_id=item.id,
            question=item.question,
            expected_facts=tuple(item.expected_facts),
            required_citation_doc_ids=tuple(uuid.UUID(d) for d in item.required_citation_doc_ids),
            forbidden_claims=tuple(item.forbidden_claims),
            canon=item.canon,
        ),
        canon=item.canon,
    )


async def _finish(
    session: AsyncSession, run: LoopRun, status: str, error: str | None = None
) -> None:
    run.status = status
    run.error = error
    await session.commit()


async def execute_loop_run(
    loop_run_id: uuid.UUID,
    *,
    session: AsyncSession,
    embedder: Embedder,
    provider_factory: ProviderFactory,
    judge: ChatProvider,
) -> None:
    """Job body. Records its outcome on the run row and never raises: an arq
    retry of a half-finished loop could double-promote."""
    run = (
        await session.execute(select(LoopRun).where(LoopRun.id == loop_run_id))
    ).scalar_one_or_none()
    if run is None:
        log.error("loop.run_missing", loop_run_id=str(loop_run_id))
        return
    workspace = (
        await session.execute(select(Workspace).where(Workspace.id == run.workspace_id))
    ).scalar_one()

    run.status = "running"
    await session.commit()
    try:
        await _execute(run, workspace, session, embedder, provider_factory, judge)
    except ArenaFidelityError as exc:
        # Amendment 3: a fidelity mismatch aborts LOUDLY - no partial verdict.
        log.error(
            "loop.arena_fidelity_abort",
            loop_run_id=str(run.id),
            workspace_id=str(workspace.id),
            error=str(exc),
        )
        await session.rollback()
        await _finish(session, run, "aborted", str(exc))
    except Exception as exc:
        log.error(
            "loop.run_failed",
            loop_run_id=str(run.id),
            workspace_id=str(workspace.id),
            error=str(exc),
        )
        await session.rollback()
        await _finish(session, run, "error", str(exc))


async def _execute(
    run: LoopRun,
    workspace: Workspace,
    session: AsyncSession,
    embedder: Embedder,
    provider_factory: ProviderFactory,
    judge: ChatProvider,
) -> None:
    stored_active, incumbent_version = await load_active_harness(session, workspace)
    run.incumbent_version = incumbent_version
    # Amendment 7: both arena sides run through the same settings-override
    # path production queries use.
    effective_incumbent = apply_settings_overrides(stored_active)

    # ── mine ────────────────────────────────────────────────────────────────
    mined = await mine_weaknesses(session, workspace, incumbent_version)
    if not mined:
        await _finish(session, run, "no_weakness")
        return
    reports = [
        await persist_weakness_report(session, workspace, incumbent_version, weakness)
        for weakness in mined
    ]
    primary, primary_report = mined[0], reports[0]
    run.weakness_report_id = primary_report.id
    await session.commit()

    # ── propose ─────────────────────────────────────────────────────────────
    proposal = propose(
        primary,
        base=stored_active,
        effective=effective_incumbent,
        knobs=load_inert_knobs(),
    )
    if proposal is None:
        await _finish(session, run, "no_proposal")
        return
    proposal_row = HarnessProposal(
        workspace_id=workspace.id,
        weakness_report_id=primary_report.id,
        base_version=incumbent_version,
        changes=[change.model_dump(mode="json") for change in proposal.changes],
        rationale=proposal.rationale,
        candidate_yaml=dump_harness(proposal.candidate),
        status="proposed",
    )
    session.add(proposal_row)
    await session.flush()
    run.proposal_id = proposal_row.id
    await session.commit()

    # ── arena ───────────────────────────────────────────────────────────────
    golden_items = (
        (
            await session.execute(
                select(GoldenItem)
                .where(GoldenItem.workspace_id == workspace.id, GoldenItem.status == "active")
                .order_by(GoldenItem.created_at, GoldenItem.id)
            )
        )
        .scalars()
        .all()
    )
    replays = [_golden_replay(item) for item in golden_items] + exemplar_replays(
        primary.exemplars
    )

    effective_candidate = apply_settings_overrides(proposal.candidate)
    settings = get_settings()
    outcome = await run_arena(
        replays,
        workspace.id,
        effective_incumbent,
        effective_candidate,
        # The ledger pair: the kernel diffs what would actually be stored.
        stored_incumbent=stored_active,
        stored_candidate=proposal.candidate,
        embedder=embedder,
        search=PgVectorSearch(session),
        incumbent_provider=provider_factory(effective_incumbent.generation.provider),
        candidate_provider=provider_factory(effective_candidate.generation.provider),
        judge=judge,
        config=EvaluatorConfig(
            judge_provider=settings.judge_provider, judge_model=settings.judge_model
        ),
        rubric=load_rubric(),
    )
    decision = outcome.decision
    run.evaluator_config_hash = decision.evaluator_config_hash
    run.verdict = decision.model_dump(mode="json")

    # ── gate verdict ────────────────────────────────────────────────────────
    # The verdict is the seal's final word; the loop only obeys it.
    if decision.verdict == "promote":
        version_row = await create_version(
            session,
            workspace,
            proposal.candidate,
            created_by="loop",
            comment=f"loop run {run.id}: {proposal.rationale}"[:500],
        )
        await activate_version(session, workspace, version_row.version)
        run.promoted_version = version_row.version
        proposal_row.status = "promoted"
        log.info(
            "loop.promoted",
            loop_run_id=str(run.id),
            workspace_id=str(workspace.id),
            version=version_row.version,
            p_value=decision.p_value,
            mean_delta=decision.mean_delta,
        )
        await _finish(session, run, "promoted")
    elif decision.verdict == "queue_for_human":
        proposal_row.status = "pending_review"
        log.info(
            "loop.queued_for_human",
            loop_run_id=str(run.id),
            workspace_id=str(workspace.id),
            changed_keys=list(decision.changed_keys),
        )
        await _finish(session, run, "queued_for_human")
    else:
        proposal_row.status = "rejected"
        log.info(
            "loop.rejected",
            loop_run_id=str(run.id),
            workspace_id=str(workspace.id),
            reasons=list(decision.reasons),
        )
        await _finish(session, run, "rejected")
