"""Domain tables. Organizations, users, and memberships mirror Clerk (JIT-provisioned
from verified token claims); workspaces, documents, and chunks are Forgeloop's own.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sqltext
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Role = Literal["owner", "admin", "member"]

ROLES: tuple[Role, ...] = ("owner", "admin", "member")

# fastembed BAAI/bge-small-en-v1.5 output dimension; changing the embedding
# model means a new column/migration, not a config flip.
EMBEDDING_DIM = 384

DocumentStatus = Literal["pending", "processing", "ready", "failed"]

DOCUMENT_STATUSES: tuple[DocumentStatus, ...] = ("pending", "processing", "ready", "failed")

HarnessCreator = Literal["user", "loop"]

HARNESS_CREATORS: tuple[HarnessCreator, ...] = ("user", "loop")

FeedbackRating = Literal["up", "down"]

FEEDBACK_RATINGS: tuple[FeedbackRating, ...] = ("up", "down")

GoldenOrigin = Literal["manual", "canonized_up", "regression_down"]

GOLDEN_ORIGINS: tuple[GoldenOrigin, ...] = ("manual", "canonized_up", "regression_down")

GoldenStatus = Literal["pending_review", "active"]

GOLDEN_STATUSES: tuple[GoldenStatus, ...] = ("pending_review", "active")

WeaknessKind = Literal["retrieval_miss", "wrong_answer", "uncited_answer", "thumbs_down"]

WEAKNESS_KINDS: tuple[WeaknessKind, ...] = (
    "retrieval_miss",
    "wrong_answer",
    "uncited_answer",
    "thumbs_down",
)

ProposalStatus = Literal["proposed", "pending_review", "promoted", "rejected"]

PROPOSAL_STATUSES: tuple[ProposalStatus, ...] = (
    "proposed",
    "pending_review",
    "promoted",
    "rejected",
)

LoopRunStatus = Literal[
    "pending",
    "running",
    "no_weakness",
    "no_proposal",
    "promoted",
    "queued_for_human",
    "rejected",
    "aborted",
    "error",
]

LOOP_RUN_STATUSES: tuple[LoopRunStatus, ...] = (
    "pending",
    "running",
    "no_weakness",
    "no_proposal",
    "promoted",
    "queued_for_human",
    "rejected",
    "aborted",
    "error",
)

PlanName = Literal["free", "pro", "team"]

PLAN_NAMES: tuple[PlanName, ...] = ("free", "pro", "team")

BillingStatus = Literal["active", "past_due", "canceled"]

BILLING_STATUSES: tuple[BillingStatus, ...] = ("active", "past_due", "canceled")

TraceSource = Literal["pipeline", "external"]

TRACE_SOURCES: tuple[TraceSource, ...] = ("pipeline", "external")

UsageMetric = Literal["traces", "loop_runs"]

USAGE_METRICS: tuple[UsageMetric, ...] = ("traces", "loop_runs")


class Base(DeclarativeBase):
    pass


class Organization(Base):
    __tablename__ = "organizations"

    # Clerk organization id (e.g. "org_2abc..."), so no surrogate key.
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class User(Base):
    __tablename__ = "users"

    # Clerk user id (e.g. "user_2abc...").
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (CheckConstraint("role IN ('owner', 'admin', 'member')", name="valid_role"),)

    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str] = mapped_column(String(50), nullable=False, default="docs_qa")
    # Pointer into harness_versions: the version the pipeline runs. Rollback
    # moves this pointer; it never rewrites version rows.
    active_harness_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class HarnessVersion(Base):
    """One immutable harness snapshot. The ledger only ever appends; a version's
    yaml is never edited after insert (activation is a workspace-pointer move)."""

    __tablename__ = "harness_versions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "version", name="uq_harness_versions_workspace_version"),
        CheckConstraint("created_by IN ('user', 'loop')", name="valid_created_by"),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    yaml: Mapped[str] = mapped_column(Text, nullable=False)
    schema_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_version: Mapped[int | None] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Document(Base):
    """An uploaded file: blob provenance plus ingestion status for polling."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'ready', 'failed')", name="valid_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    blob_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Trace(Base):
    """One structured, replayable record per query — the fuel of the future
    self-improvement loop. References chunk ids, NEVER document text."""

    __tablename__ = "traces"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    harness_version: Mapped[int] = mapped_column(Integer, nullable=False)
    mode: Mapped[str] = mapped_column(String(50), nullable=False)
    raw_query: Mapped[str] = mapped_column(Text, nullable=False)
    rewritten_query: Mapped[str] = mapped_column(Text, nullable=False)
    # [{"chunk_id": uuid-str, "score": float}, ...] — ids and scores only.
    retrieved: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    # [{"marker": int, "chunk_id": uuid-str, "claim": answer-span}, ...]
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    # 'pipeline' rows come from our own RAG pipeline; 'external' rows arrive
    # via POST /traces/ingest (the wedge: any agent's traces). The miner only
    # mines pipeline rows until the arena can shadow-replay external agents.
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pipeline", server_default="pipeline"
    )
    # Indexed: retention cleanup and the traces page both scan by time.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class TraceFeedback(Base):
    """One feedback row per (trace, user); posting again upserts in place."""

    __tablename__ = "trace_feedback"
    __table_args__ = (CheckConstraint("rating IN ('up', 'down')", name="valid_rating"),)

    trace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("traces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    rating: Mapped[str] = mapped_column(String(4), nullable=False)
    correction: Mapped[str | None] = mapped_column(Text)
    missed_source: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class GoldenItem(Base):
    """One golden evaluation case. SNAPSHOTS everything it needs from its source
    trace (traces are ephemeral — see CLAUDE.md field notes); source_trace_id is
    a debugging breadcrumb that nulls out when the retention sweep runs."""

    __tablename__ = "golden_items"
    __table_args__ = (
        CheckConstraint(
            "origin IN ('manual', 'canonized_up', 'regression_down')", name="valid_origin"
        ),
        CheckConstraint("status IN ('pending_review', 'active')", name="valid_status"),
        # One canonized item and one regression draft per trace, at most.
        # NULL source_trace_id rows (manual items) never collide.
        UniqueConstraint("source_trace_id", "origin", name="uq_golden_items_trace_origin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    # list[str]: statements the answer must entail (lexical+fuzzy checked).
    expected_facts: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sqltext("'[]'::jsonb")
    )
    # list[uuid-str]: documents the answer must cite from.
    required_citation_doc_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sqltext("'[]'::jsonb")
    )
    # list[str]: statements the answer must NOT contain.
    forbidden_claims: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sqltext("'[]'::jsonb")
    )
    origin: Mapped[str] = mapped_column(String(20), nullable=False)
    # canon items are the zero-regression set for the future promotion gate.
    canon: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # regression_down drafts land as pending_review; a human confirms to active.
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    source_trace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("traces.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EvalReport(Base):
    """One stored evaluation run. items embeds full per-item results (question
    text included — snapshot doctrine); evaluator_config_hash makes reports
    from different evaluator configurations incomparable by construction."""

    __tablename__ = "eval_reports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    harness_version: Mapped[int] = mapped_column(Integer, nullable=False)
    evaluator_config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # [{golden_item_id, question, checks: {name: bool}, deterministic_score,
    #   judge_score, judge_reasons, item_score, latency_ms, cost_usd}, ...]
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WeaknessReport(Base):
    """One mined weakness of the ACTIVE harness. exemplars SNAPSHOT everything
    they need from their source traces (query text, answer summary, prompt
    hash, feedback) — traces are ephemeral, so the trace ids inside exemplars
    are debugging breadcrumbs, never data dependencies."""

    __tablename__ = "weakness_reports"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('retrieval_miss', 'wrong_answer', 'uncited_answer', 'thumbs_down')",
            name="valid_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The harness version the mined traces ran under (the incumbent at mine time).
    harness_version: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    # [{trace_id, query_text, answer_summary, prompt_hash, rating, correction,
    #   missed_source}, ...] — full snapshots per the field-note doctrine.
    exemplars: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class HarnessProposal(Base):
    """One candidate harness mutation, born from a weakness report and bounded
    by the schema whitelist + inert sidecar. candidate_yaml snapshots the full
    proposed harness so the proposal survives its inputs."""

    __tablename__ = "harness_proposals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('proposed', 'pending_review', 'promoted', 'rejected')",
            name="valid_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    weakness_report_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("weakness_reports.id", ondelete="SET NULL")
    )
    base_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # [{"key": dotted-key, "before": json, "after": json}, ...]
    changes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_yaml: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="proposed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class LoopRun(Base):
    """One end-to-end pass of the self-improvement loop: mine -> propose ->
    arena -> gate. verdict embeds the kernel GateDecision verbatim; statuses
    walk pending -> running -> one terminal state."""

    __tablename__ = "loop_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'no_weakness', 'no_proposal', 'promoted', "
            "'queued_for_human', 'rejected', 'aborted', 'error')",
            name="valid_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    incumbent_version: Mapped[int | None] = mapped_column(Integer)
    # Set only on promotion: the harness version the loop created and activated.
    promoted_version: Mapped[int | None] = mapped_column(Integer)
    weakness_report_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("weakness_reports.id", ondelete="SET NULL")
    )
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("harness_proposals.id", ondelete="SET NULL")
    )
    evaluator_config_hash: Mapped[str | None] = mapped_column(String(64))
    # The kernel GateDecision, dumped verbatim (reasons, p_value, budgets...).
    verdict: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class OrgBilling(Base):
    """The entitlements table: one row per org, written ONLY by the Stripe
    webhook handlers (and test/seed helpers). Orgs without a row are on the
    free plan by construction — reads never create rows."""

    __tablename__ = "org_billing"
    __table_args__ = (
        CheckConstraint("plan IN ('free', 'pro', 'team')", name="valid_plan"),
        CheckConstraint("status IN ('active', 'past_due', 'canceled')", name="valid_status"),
    )

    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    plan: Mapped[str] = mapped_column(String(8), nullable=False, default="free")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    seats: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64), index=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64))
    # Stripe's billing period; free orgs use the calendar month instead.
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class UsageCounter(Base):
    """Metered usage per org, metric, and billing period. period_start is the
    org's period anchor at increment time, so caps reset exactly at period
    boundaries — a new period is simply a new row."""

    __tablename__ = "usage_counters"
    __table_args__ = (CheckConstraint("metric IN ('traces', 'loop_runs')", name="valid_metric"),)

    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    metric: Mapped[str] = mapped_column(String(16), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ApiKey(Base):
    """A workspace-bound programmatic credential. The secret is hashed at
    rest; `prefix` (flk_ + 8 hex) identifies a key in UIs and lookups without
    revealing it. Revocation keeps the row - an audit trail, not a delete."""

    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Denormalized so key auth resolves an org without joining workspaces.
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Chunk(Base):
    """One embedded slice of a document. workspace_id is denormalized onto every
    row so retrieval is tenancy-scoped without a join."""

    __tablename__ = "chunks"
    # Unique per (document, position) — deliberately NOT unique on chunk_hash:
    # re-ingesting the same file must coexist with identical hashes.
    __table_args__ = (UniqueConstraint("document_id", "ord", name="uq_chunks_document_ord"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ord: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sqltext("'{}'::jsonb")
    )
