"""Seed a demo workspace for the Evolution page and its Playwright test.

Fabricates the ledger directly (no worker, no LLM): v1 genesis, v2 promoted
by the loop (knob-only), one arena-validated proposal parked in the review
queue, weakness reports across pipeline stages, and eval reports per version.
A second workspace demonstrates stasis (three settled runs, zero promotions).

Verdicts are built through the kernel GateDecision model, so the seeded JSON
can never drift from the real gate's shape. Run from apps/api:

    uv run python scripts/seed_demo.py

Prints one JSON line: {"workspace_id": ..., "stasis_workspace_id": ...}.
"""

import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db import get_sessionmaker
from app.harness.service import dump_harness, parse_harness, seed_harness_v1
from app.kernel import GateDecision, Harness
from app.models import (
    EvalReport,
    HarnessProposal,
    HarnessVersion,
    LoopRun,
    Organization,
    OrgBilling,
    User,
    WeaknessReport,
    Workspace,
)

ORG = "org_dev"  # the dev-bypass identity the web app runs as
NOW = datetime.now(UTC)

GROUNDING_RULE = (
    "Only make claims directly supported by the retrieved data; "
    "if the data is insufficient, say so instead of guessing."
)

EVALUATOR_HASH = "f00d" * 16


def _decision(
    verdict: str,
    changed_keys: tuple[str, ...],
    *,
    incumbent_mean: float,
    candidate_mean: float,
    p_value: float,
) -> dict[str, object]:
    """A shape-honest GateDecision dump for a seeded run."""
    return GateDecision(
        verdict=verdict,  # type: ignore[arg-type]
        changed_keys=changed_keys,
        promote=True,
        evaluator_config_hash=EVALUATOR_HASH,
        item_count=8,
        incumbent_mean_quality=incumbent_mean,
        candidate_mean_quality=candidate_mean,
        mean_delta=candidate_mean - incumbent_mean,
        p_value=p_value,
        quality_significant=True,
        canon_regressions=(),
        candidate_median_latency_ms=412.0,
        candidate_median_cost_usd=0.0006,
        budget_latency_pass=True,
        budget_cost_pass=True,
        reasons=(
            f"quality: mean delta {candidate_mean - incumbent_mean:+.4f}, "
            f"p={p_value:.4f} (alpha=0.05) -> significant",
            "canon: zero regressions",
            "latency: candidate median 412ms vs budget 30000ms -> pass",
            "cost: candidate median $0.00060 vs budget $0.05 -> pass",
        ),
    ).model_dump(mode="json")


def _exemplars(count: int, kind: str) -> list[dict[str, object]]:
    return [
        {
            "trace_id": str(uuid.uuid4()),
            "query_text": f"demo {kind} exemplar question {index + 1}?",
            "answer_summary": "A snapshotted answer summary from the traced reply.",
            "prompt_hash": f"{index:x}" * 64,
            "rating": "down",
            "correction": "that is wrong" if kind == "wrong_answer" else None,
            "missed_source": "the annex ledger" if kind == "retrieval_miss" else None,
        }
        for index in range(count)
    ]


def _eval_report(
    workspace_id: uuid.UUID, version: int, score: float, at: datetime
) -> EvalReport:
    return EvalReport(
        workspace_id=workspace_id,
        harness_version=version,
        evaluator_config_hash=EVALUATOR_HASH,
        overall_score=score,
        item_count=1,
        items=[
            {
                "item_id": str(uuid.uuid4()),
                "question": "How is Aurora Station powered?",
                "canon": True,
                "checks": {"citations_present": True, "citations_resolve": True},
                "deterministic_score": round(min(1.0, score + 0.1), 3),
                "judge_score": score,
                "judge_reasons": ["grounded in the retrieved data"],
                "item_score": score,
                "latency_ms": 412,
                "cost_usd": 0.0006,
            }
        ],
        created_at=at,
    )


async def seed() -> dict[str, str]:
    async with get_sessionmaker()() as session:
        org = await session.execute(select(Organization).where(Organization.id == ORG))
        if org.scalar_one_or_none() is None:
            session.add(Organization(id=ORG, name="Dev Org"))
        user = await session.execute(select(User).where(User.id == "user_dev"))
        if user.scalar_one_or_none() is None:
            session.add(User(id="user_dev", email="dev@example.com"))
        # Team plan: the demo drives the human review queue (Team-gated) and
        # creates several workspaces (free caps at one).
        billing = await session.execute(select(OrgBilling).where(OrgBilling.org_id == ORG))
        row = billing.scalar_one_or_none()
        if row is None:
            session.add(OrgBilling(org_id=ORG, plan="team", status="active", seats=5))
        else:
            row.plan, row.status = "team", "active"
        await session.flush()

        # ── the evolution demo workspace ────────────────────────────────────
        workspace = Workspace(
            org_id=ORG,
            name=f"Evolution Demo {uuid.uuid4().hex[:6]}",
            mode="docs_qa",
            created_at=NOW - timedelta(days=9),
        )
        session.add(workspace)
        await session.flush()
        v1 = await seed_harness_v1(session, workspace)
        v1.created_at = NOW - timedelta(days=9)

        base: Harness = parse_harness(v1.yaml)
        widened = base.model_copy(
            update={"retrieval": base.retrieval.model_copy(update={"top_k": 10})}
        )
        run1_id = uuid.uuid4()
        v2 = HarnessVersion(
            workspace_id=workspace.id,
            version=2,
            yaml=dump_harness(widened),
            schema_valid=True,
            created_by="loop",
            parent_version=1,
            comment=f"loop run {run1_id}: 5 exemplar(s) named a missed source: widen "
            "retrieval.top_k 5 -> 10 so the evidence can reach the prompt",
            created_at=NOW - timedelta(days=3),
        )
        session.add(v2)
        workspace.active_harness_version = 2
        await session.flush()

        w1 = WeaknessReport(
            workspace_id=workspace.id,
            harness_version=1,
            kind="retrieval_miss",
            summary="5 trace(s) under harness v1: down-rated answers where the user "
            "named a missed source",
            exemplars=_exemplars(5, "retrieval_miss"),
            created_at=NOW - timedelta(days=3, hours=1),
        )
        w2 = WeaknessReport(
            workspace_id=workspace.id,
            harness_version=2,
            kind="wrong_answer",
            summary="3 trace(s) under harness v2: down-rated answers the user corrected",
            exemplars=_exemplars(3, "wrong_answer"),
            created_at=NOW - timedelta(days=1),
        )
        w3 = WeaknessReport(
            workspace_id=workspace.id,
            harness_version=2,
            kind="uncited_answer",
            summary="2 trace(s) under harness v2: answers that cited nothing from the "
            "retrieved data",
            exemplars=_exemplars(2, "uncited_answer"),
            created_at=NOW - timedelta(hours=20),
        )
        session.add_all([w1, w2, w3])
        await session.flush()

        p1 = HarnessProposal(
            workspace_id=workspace.id,
            weakness_report_id=w1.id,
            base_version=1,
            changes=[{"key": "retrieval.top_k", "before": 5, "after": 10}],
            rationale="5 exemplar(s) named a missed source: widen retrieval.top_k 5 -> 10 "
            "so the evidence can reach the prompt",
            candidate_yaml=dump_harness(widened),
            status="promoted",
            created_at=NOW - timedelta(days=3, minutes=30),
        )
        ruled = widened.model_copy(
            update={
                "prompt": widened.prompt.model_copy(
                    update={"answer_rules": (*widened.prompt.answer_rules, GROUNDING_RULE)}
                )
            }
        )
        p2 = HarnessProposal(
            workspace_id=workspace.id,
            weakness_report_id=w2.id,
            base_version=2,
            changes=[
                {
                    "key": "prompt.answer_rules",
                    "before": list(widened.prompt.answer_rules),
                    "after": list(ruled.prompt.answer_rules),
                }
            ],
            rationale="3 down-rated exemplar(s): add an explicit grounding rule",
            candidate_yaml=dump_harness(ruled),
            status="pending_review",
            created_at=NOW - timedelta(hours=18),
        )
        session.add_all([p1, p2])
        await session.flush()

        session.add_all(
            [
                LoopRun(
                    id=run1_id,
                    workspace_id=workspace.id,
                    status="promoted",
                    incumbent_version=1,
                    promoted_version=2,
                    weakness_report_id=w1.id,
                    proposal_id=p1.id,
                    evaluator_config_hash=EVALUATOR_HASH,
                    verdict=_decision(
                        "promote",
                        ("retrieval.top_k",),
                        incumbent_mean=0.61,
                        candidate_mean=0.82,
                        p_value=0.0005,
                    ),
                    created_at=NOW - timedelta(days=3, minutes=45),
                ),
                LoopRun(
                    workspace_id=workspace.id,
                    status="queued_for_human",
                    incumbent_version=2,
                    weakness_report_id=w2.id,
                    proposal_id=p2.id,
                    evaluator_config_hash=EVALUATOR_HASH,
                    verdict=_decision(
                        "queue_for_human",
                        ("prompt.answer_rules",),
                        incumbent_mean=0.79,
                        candidate_mean=0.88,
                        p_value=0.0020,
                    ),
                    created_at=NOW - timedelta(hours=18, minutes=10),
                ),
            ]
        )
        session.add_all(
            [
                _eval_report(workspace.id, 1, 0.58, NOW - timedelta(days=8)),
                _eval_report(workspace.id, 1, 0.62, NOW - timedelta(days=4)),
                _eval_report(workspace.id, 2, 0.81, NOW - timedelta(days=2)),
            ]
        )

        # ── the stasis demo workspace: settled runs, zero promotions ────────
        stasis = Workspace(
            org_id=ORG,
            name=f"Stasis Demo {uuid.uuid4().hex[:6]}",
            mode="docs_qa",
            created_at=NOW - timedelta(days=6),
        )
        session.add(stasis)
        await session.flush()
        await seed_harness_v1(session, stasis)
        for days, status in ((3, "rejected"), (2, "no_weakness"), (1, "rejected")):
            session.add(
                LoopRun(
                    workspace_id=stasis.id,
                    status=status,
                    incumbent_version=1,
                    created_at=NOW - timedelta(days=days),
                )
            )

        await session.commit()
        return {"workspace_id": str(workspace.id), "stasis_workspace_id": str(stasis.id)}


if __name__ == "__main__":
    ids = asyncio.run(seed())
    json.dump(ids, sys.stdout)
    print()
