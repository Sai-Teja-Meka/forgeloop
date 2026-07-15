"""Run the sealed evaluator over a workspace's golden set; browse stored reports.

POST /workspaces/{workspace_id}/evaluate replays every ACTIVE golden item
against the active harness (with the same env overrides real queries get),
scores them with the kernel evaluator, and stores the report. Synchronous by
design in Prompt 6 — golden sets are small; Prompt 7's arena moves bulk
replays to the worker.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.adapters.vector_search import PgVectorSearch
from app.db import SessionDep
from app.deps import EmbedderDep, JudgeDep, ProviderFactoryDep
from app.harness.service import (
    HarnessVersionNotFoundError,
    apply_settings_overrides,
    load_active_harness,
)
from app.kernel import (
    EvaluatorConfig,
    GoldenSpec,
    JudgeParseError,
    ProviderError,
    evaluate_golden_set,
    load_rubric,
)
from app.models import EvalReport, GoldenItem
from app.providers.factory import ProviderNotConfiguredError
from app.settings import get_settings
from app.tenancy import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["evaluate"])


class ItemEvalOut(BaseModel):
    item_id: uuid.UUID
    question: str
    canon: bool
    checks: dict[str, bool]
    deterministic_score: float
    judge_score: float
    judge_reasons: list[str]
    item_score: float
    latency_ms: int
    cost_usd: float


class EvalReportSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    harness_version: int
    evaluator_config_hash: str
    overall_score: float
    item_count: int


class EvalReportOut(EvalReportSummaryOut):
    items: list[ItemEvalOut]


def _spec(item: GoldenItem) -> GoldenSpec:
    return GoldenSpec(
        item_id=item.id,
        question=item.question,
        expected_facts=tuple(item.expected_facts),
        required_citation_doc_ids=tuple(uuid.UUID(d) for d in item.required_citation_doc_ids),
        forbidden_claims=tuple(item.forbidden_claims),
        canon=item.canon,
    )


@router.post("/evaluate", status_code=status.HTTP_201_CREATED)
async def evaluate_workspace(
    workspace: WorkspaceDep,
    session: SessionDep,
    embedder: EmbedderDep,
    provider_factory: ProviderFactoryDep,
    judge: JudgeDep,
) -> EvalReportOut:
    items = (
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
    if not items:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="This workspace has no active golden items to evaluate",
        )

    try:
        active, harness_version = await load_active_harness(session, workspace)
    except HarnessVersionNotFoundError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    harness = apply_settings_overrides(active)

    try:
        provider = provider_factory(harness.generation.provider)
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    settings = get_settings()
    config = EvaluatorConfig(
        judge_provider=settings.judge_provider, judge_model=settings.judge_model
    )
    try:
        outcome = await evaluate_golden_set(
            [_spec(item) for item in items],
            workspace.id,
            harness,
            embedder=embedder,
            search=PgVectorSearch(session),
            provider=provider,
            judge=judge,
            config=config,
            rubric=load_rubric(),
        )
    except (JudgeParseError, ProviderError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    report = EvalReport(
        workspace_id=workspace.id,
        harness_version=harness_version,
        evaluator_config_hash=outcome.evaluator_config_hash,
        overall_score=outcome.overall_score,
        item_count=len(outcome.items),
        items=[item.model_dump(mode="json") for item in outcome.items],
    )
    session.add(report)
    await session.flush()
    return EvalReportOut(
        **EvalReportSummaryOut.model_validate(report).model_dump(),
        items=[ItemEvalOut.model_validate(i) for i in report.items],
    )


@router.get("/eval-reports")
async def list_eval_reports(
    workspace: WorkspaceDep, session: SessionDep
) -> list[EvalReportSummaryOut]:
    """Newest first — the report history the web page renders."""
    rows = (
        await session.execute(
            select(EvalReport)
            .where(EvalReport.workspace_id == workspace.id)
            .order_by(EvalReport.created_at.desc(), EvalReport.id)
        )
    ).scalars()
    return [EvalReportSummaryOut.model_validate(r) for r in rows]


@router.get("/eval-reports/{report_id}")
async def get_eval_report(
    report_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> EvalReportOut:
    report = (
        await session.execute(
            select(EvalReport).where(
                EvalReport.id == report_id, EvalReport.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Eval report not found")
    return EvalReportOut(
        **EvalReportSummaryOut.model_validate(report).model_dump(),
        items=[ItemEvalOut.model_validate(i) for i in report.items],
    )
