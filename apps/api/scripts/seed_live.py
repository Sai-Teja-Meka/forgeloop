"""Seed a LIVING demo: the Evolution page is alive on first login, never empty.

Unlike scripts/seed_demo.py (a fast, fabricated fixture for the Playwright
e2e), this seeds a real, browsable workspace:

- the fixture corpus actually INGESTED (real fastembed vectors, so queries
  retrieve), via the same run_ingest the worker uses;
- golden items (one canon);
- pre-baked traces with MIXED up/down feedback, referencing real chunk ids;
- TWO completed loop promotions (v1 -> v2 -> v3, both knob-only auto-promotes)
  with eval reports whose scores rise across versions;
- a THIRD loop pass on the active version whose PROMPT-tier proposal cleared the
  arena but is parked `pending_review` by the sealed gate — so the review queue
  (the machine asking permission) is live on first login too, not only the
  knob-only auto-promotions.

Wired to `make seed-demo`. Run from apps/api:  uv run python scripts/seed_live.py

Idempotent by construction: each run creates a fresh, timestamp-named
workspace under the demo org, so re-running never corrupts an existing one.
"""

import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.blob import LocalBlobStore
from app.adapters.embedder import FastembedEmbedder
from app.db import get_sessionmaker
from app.harness.service import dump_harness, parse_harness, seed_harness_v1
from app.ingest import run_ingest
from app.kernel import GateDecision, Harness, PromotionVerdict
from app.models import (
    Chunk,
    Document,
    EvalReport,
    GoldenItem,
    HarnessProposal,
    HarnessVersion,
    LoopRun,
    Organization,
    OrgBilling,
    Trace,
    TraceFeedback,
    User,
    WeaknessReport,
    Workspace,
)
from app.settings import get_settings

ORG = "org_dev"  # the dev-bypass identity the web app runs as
USER = "user_dev"
NOW = datetime.now(UTC)
CORPUS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "corpus"
EVALUATOR_HASH = "deadbeef" * 8  # a valid 64-char hex stand-in for the demo

# The grounding rule the third (prompt-tier) proposal would add. Editing what
# the product SAYS is exactly the class of change the sealed gate parks for a
# human, no matter how good the arena numbers look.
GROUNDING_RULE = (
    "Only make claims directly supported by the retrieved data; "
    "if the data is insufficient, say so instead of guessing."
)


def _decision(
    changed: tuple[str, ...],
    inc: float,
    cand: float,
    p: float,
    *,
    verdict: PromotionVerdict = "promote",
) -> dict[str, object]:
    """A shape-honest GateDecision dump (built through the kernel model so seeded
    verdicts can never drift from the real gate's shape). Every seeded run here
    PASSED its gates (`promote=True`); `verdict` carries the tier the sealed gate
    assigns from the diff — knob-only lands itself ("promote"), a prompt.* change
    parks for a human ("queue_for_human")."""
    tier_reason = (
        f"tier: changed {list(changed)} -> knob-only, may land itself"
        if verdict == "promote"
        else f"tier: changed {list(changed)} -> needs a human"
    )
    return GateDecision(
        verdict=verdict,
        changed_keys=changed,
        promote=True,
        evaluator_config_hash=EVALUATOR_HASH,
        item_count=6,
        incumbent_mean_quality=inc,
        candidate_mean_quality=cand,
        mean_delta=cand - inc,
        p_value=p,
        quality_significant=True,
        canon_regressions=(),
        candidate_median_latency_ms=118.0,
        candidate_median_cost_usd=0.0,
        budget_latency_pass=True,
        budget_cost_pass=True,
        reasons=(
            f"quality: mean delta {cand - inc:+.4f}, p={p:.4f} (alpha=0.05) -> significant",
            "canon: zero regressions",
            tier_reason,
        ),
    ).model_dump(mode="json")


async def _ingest_corpus(
    session: AsyncSession,
    blob: LocalBlobStore,
    embedder: FastembedEmbedder,
    workspace: Workspace,
) -> list[uuid.UUID]:
    """Put each fixture file through the real ingest path; return chunk ids."""
    for path in sorted(CORPUS.iterdir()):
        key = await blob.put(path.read_bytes())
        document = Document(
            workspace_id=workspace.id,
            filename=path.name,
            kind=path.suffix.lstrip("."),
            blob_key=key,
            status="pending",
        )
        session.add(document)
        await session.flush()
        await run_ingest(document.id, session=session, blob=blob, embedder=embedder)
    return list(
        (await session.execute(select(Chunk.id).where(Chunk.workspace_id == workspace.id)))
        .scalars()
        .all()
    )


async def seed() -> dict[str, str]:
    settings = get_settings()
    blob = LocalBlobStore(settings.blob_dir)
    embedder = FastembedEmbedder()

    async with get_sessionmaker()() as session:
        if (
            await session.execute(select(Organization).where(Organization.id == ORG))
        ).scalar_one_or_none() is None:
            session.add(Organization(id=ORG, name="Dev Org"))
        if (
            await session.execute(select(User).where(User.id == USER))
        ).scalar_one_or_none() is None:
            session.add(User(id=USER, email="dev@example.com"))
        billing = (
            await session.execute(select(OrgBilling).where(OrgBilling.org_id == ORG))
        ).scalar_one_or_none()
        if billing is None:
            session.add(OrgBilling(org_id=ORG, plan="team", status="active", seats=5))
        else:
            billing.plan, billing.status = "team", "active"

        workspace = Workspace(
            org_id=ORG,
            name=f"Forgeloop Live Demo {uuid.uuid4().hex[:6]}",
            mode="docs_qa",
            created_at=NOW - timedelta(days=12),
        )
        session.add(workspace)
        await session.flush()

        # ── v1 genesis, then the real corpus ingested under it ──────────────
        v1 = await seed_harness_v1(session, workspace)
        v1.created_at = NOW - timedelta(days=12)
        chunk_ids = await _ingest_corpus(session, blob, embedder, workspace)

        # ── two knob-only promotions: top_k 5 -> 10 -> 15 ──────────────────
        base: Harness = parse_harness(v1.yaml)
        v2_harness = base.model_copy(
            update={"retrieval": base.retrieval.model_copy(update={"top_k": 10})}
        )
        v3_harness = v2_harness.model_copy(
            update={"retrieval": v2_harness.retrieval.model_copy(update={"top_k": 15})}
        )
        run1, run2 = uuid.uuid4(), uuid.uuid4()
        session.add_all(
            [
                HarnessVersion(
                    workspace_id=workspace.id,
                    version=2,
                    yaml=dump_harness(v2_harness),
                    schema_valid=True,
                    created_by="loop",
                    parent_version=1,
                    comment=f"loop run {run1}: widen retrieval.top_k 5 -> 10",
                    created_at=NOW - timedelta(days=7),
                ),
                HarnessVersion(
                    workspace_id=workspace.id,
                    version=3,
                    yaml=dump_harness(v3_harness),
                    schema_valid=True,
                    created_by="loop",
                    parent_version=2,
                    comment=f"loop run {run2}: widen retrieval.top_k 10 -> 15",
                    created_at=NOW - timedelta(days=2),
                ),
            ]
        )
        workspace.active_harness_version = 3
        await session.flush()

        w1 = WeaknessReport(
            workspace_id=workspace.id,
            harness_version=1,
            kind="retrieval_miss",
            summary="4 trace(s) under harness v1: down-rated answers where the user "
            "named a missed source",
            exemplars=[
                {
                    "trace_id": str(uuid.uuid4()),
                    "query_text": f"where is the {topic} recorded?",
                    "answer_summary": "The answer omitted the relevant section.",
                    "prompt_hash": f"{i:x}" * 64,
                    "source": "pipeline",
                    "rating": "down",
                    "correction": None,
                    "missed_source": "the appendix",
                }
                for i, topic in enumerate(("berth fee", "harbor curfew", "dock ledger", "tariff"))
            ],
            created_at=NOW - timedelta(days=7, hours=1),
        )
        w2 = WeaknessReport(
            workspace_id=workspace.id,
            harness_version=2,
            kind="retrieval_miss",
            summary="3 trace(s) under harness v2: down-rated answers where the user "
            "named a missed source",
            exemplars=[
                {
                    "trace_id": str(uuid.uuid4()),
                    "query_text": f"which orchid {q}?",
                    "answer_summary": "Partial answer; missed the catalog row.",
                    "prompt_hash": f"{i + 4:x}" * 64,
                    "source": "pipeline",
                    "rating": "down",
                    "correction": None,
                    "missed_source": "the orchid catalog",
                }
                for i, q in enumerate(("blooms in winter", "needs full sun", "is fragrant"))
            ],
            created_at=NOW - timedelta(days=2, hours=1),
        )
        session.add_all([w1, w2])
        await session.flush()

        p1 = HarnessProposal(
            workspace_id=workspace.id,
            weakness_report_id=w1.id,
            base_version=1,
            changes=[{"key": "retrieval.top_k", "before": 5, "after": 10}],
            rationale="4 exemplar(s) named a missed source: widen retrieval.top_k 5 -> 10",
            candidate_yaml=dump_harness(v2_harness),
            status="promoted",
            created_at=NOW - timedelta(days=7, minutes=20),
        )
        p2 = HarnessProposal(
            workspace_id=workspace.id,
            weakness_report_id=w2.id,
            base_version=2,
            changes=[{"key": "retrieval.top_k", "before": 10, "after": 15}],
            rationale="3 exemplar(s) named a missed source: widen retrieval.top_k 10 -> 15",
            candidate_yaml=dump_harness(v3_harness),
            status="promoted",
            created_at=NOW - timedelta(days=2, minutes=20),
        )
        session.add_all([p1, p2])
        await session.flush()

        session.add_all(
            [
                LoopRun(
                    id=run1,
                    workspace_id=workspace.id,
                    status="promoted",
                    incumbent_version=1,
                    promoted_version=2,
                    weakness_report_id=w1.id,
                    proposal_id=p1.id,
                    evaluator_config_hash=EVALUATOR_HASH,
                    verdict=_decision(("retrieval.top_k",), 0.58, 0.74, 0.0008),
                    created_at=NOW - timedelta(days=7, minutes=25),
                ),
                LoopRun(
                    id=run2,
                    workspace_id=workspace.id,
                    status="promoted",
                    incumbent_version=2,
                    promoted_version=3,
                    weakness_report_id=w2.id,
                    proposal_id=p2.id,
                    evaluator_config_hash=EVALUATOR_HASH,
                    verdict=_decision(("retrieval.top_k",), 0.74, 0.86, 0.0015),
                    created_at=NOW - timedelta(days=2, minutes=25),
                ),
            ]
        )
        # ── a third pass on the ACTIVE version: a wrong-answer weakness drives a
        #    PROMPT-tier proposal. It clears the arena (significant win, zero
        #    canon regressions, budgets intact) but the sealed gate parks any
        #    prompt.* diff for a human — so the living demo also shows the review
        #    queue, not only knob-only auto-promotions. No new version:
        #    pending_review never ticks the clock. ────────────────────────────
        v4_prompt = v3_harness.model_copy(
            update={
                "prompt": v3_harness.prompt.model_copy(
                    update={"answer_rules": (*v3_harness.prompt.answer_rules, GROUNDING_RULE)}
                )
            }
        )
        w3 = WeaknessReport(
            workspace_id=workspace.id,
            harness_version=3,
            kind="wrong_answer",
            summary="3 trace(s) under harness v3: down-rated answers the user corrected",
            exemplars=[
                {
                    "trace_id": str(uuid.uuid4()),
                    "query_text": question,
                    "answer_summary": "The answer asserted something the retrieved data "
                    "did not support.",
                    "prompt_hash": f"{i + 7:x}" * 64,
                    "source": "pipeline",
                    "rating": "down",
                    "correction": correction,
                    "missed_source": None,
                }
                for i, (question, correction) in enumerate(
                    (
                        ("is the station coal powered?", "no, it is solar"),
                        ("is it a cactus?", "it is an orchid"),
                        ("does the harbor stay open all night?", "it closes at curfew"),
                    )
                )
            ],
            created_at=NOW - timedelta(hours=8),
        )
        session.add(w3)
        await session.flush()

        p3 = HarnessProposal(
            workspace_id=workspace.id,
            weakness_report_id=w3.id,
            base_version=3,
            changes=[
                {
                    "key": "prompt.answer_rules",
                    "before": list(v3_harness.prompt.answer_rules),
                    "after": list(v4_prompt.prompt.answer_rules),
                }
            ],
            rationale="3 down-rated exemplar(s) the user corrected: add an explicit "
            "grounding rule so the model stops asserting past the evidence",
            candidate_yaml=dump_harness(v4_prompt),
            status="pending_review",
            created_at=NOW - timedelta(hours=7),
        )
        session.add(p3)
        await session.flush()

        session.add(
            LoopRun(
                workspace_id=workspace.id,
                status="queued_for_human",
                incumbent_version=3,
                weakness_report_id=w3.id,
                proposal_id=p3.id,
                evaluator_config_hash=EVALUATOR_HASH,
                verdict=_decision(
                    ("prompt.answer_rules",), 0.86, 0.92, 0.0021, verdict="queue_for_human"
                ),
                created_at=NOW - timedelta(hours=6),
            )
        )

        session.add_all(
            [
                _eval_report(workspace.id, 1, 0.58, NOW - timedelta(days=11)),
                _eval_report(workspace.id, 2, 0.74, NOW - timedelta(days=6)),
                _eval_report(workspace.id, 3, 0.86, NOW - timedelta(days=1)),
            ]
        )

        # ── golden items (one canon) ────────────────────────────────────────
        session.add_all(
            [
                GoldenItem(
                    workspace_id=workspace.id,
                    question="How is Aurora Station powered?",
                    expected_facts=["solar"],
                    canon=True,
                    origin="manual",
                    status="active",
                ),
                GoldenItem(
                    workspace_id=workspace.id,
                    question="What does the harbor manual regulate?",
                    origin="manual",
                    status="active",
                ),
                GoldenItem(
                    workspace_id=workspace.id,
                    question="Which orchid blooms in winter?",
                    forbidden_claims=["cactus"],
                    origin="manual",
                    status="active",
                ),
            ]
        )

        # ── pre-baked traces with mixed ratings, on real chunk ids ──────────
        sample = chunk_ids[:3] if chunk_ids else [uuid.uuid4()]
        questions = [
            ("How is Aurora Station powered?", "up", None, None),
            ("When does the harbor open?", "up", None, None),
            ("Who commands Aurora Station?", "up", None, None),
            ("Is the station coal powered?", "down", "no, it is solar", None),
            ("Where is the dock ledger?", "down", None, "the appendix"),
            ("Is it a cactus?", "down", "it is an orchid", None),
        ]
        for index, (question, rating, correction, missed) in enumerate(questions):
            chunk_id = sample[index % len(sample)]
            trace = Trace(
                workspace_id=workspace.id,
                harness_version=3,
                mode="docs_qa",
                source="pipeline",
                raw_query=question,
                rewritten_query=question,
                retrieved=[{"chunk_id": str(chunk_id), "score": 0.82}],
                prompt_hash=f"{index:x}" * 64,
                answer=f"Demo answer for: {question} [1]",
                citations=[{"marker": 1, "chunk_id": str(chunk_id), "claim": "demo"}],
                provider="canned",
                model="canned",
                tokens_in=20,
                tokens_out=12,
                cost_usd=0.0,
                latency_ms=110,
                created_at=NOW - timedelta(hours=index + 1),
            )
            session.add(trace)
            await session.flush()
            session.add(
                TraceFeedback(
                    trace_id=trace.id,
                    user_id=USER,
                    rating=rating,
                    correction=correction,
                    missed_source=missed,
                )
            )

        await session.commit()
        return {"workspace_id": str(workspace.id), "org_id": ORG}


def _eval_report(workspace_id: uuid.UUID, version: int, score: float, at: datetime) -> EvalReport:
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
                "deterministic_score": round(min(1.0, score + 0.05), 3),
                "judge_score": score,
                "judge_reasons": ["grounded in the retrieved data"],
                "item_score": score,
                "latency_ms": 110,
                "cost_usd": 0.0,
            }
        ],
        created_at=at,
    )


if __name__ == "__main__":
    ids = asyncio.run(seed())
    json.dump(ids, sys.stdout)
    print()
