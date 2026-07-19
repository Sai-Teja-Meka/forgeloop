"""Frozen kernel types.

The Harness mirrors the Prompt-4 mutable-key schema EXACTLY (chunking,
retrieval, query, prompt, generation) so a mode template that validates as a
Harness can seed harness_versions v1 verbatim in the next prompt.
"""

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

Vector = list[float]
DocKind = Literal["pdf", "docx", "txt", "md", "csv"]
# "canned" is the deterministic in-process provider for e2e, demos, and load
# smoke — the factory refuses to construct it when FORGELOOP_ENV=production.
ProviderName = Literal["anthropic", "groq", "gemini", "ollama", "canned"]

Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
SystemBlock = Annotated[str, Field(min_length=1, max_length=2000)]
Rule = Annotated[str, Field(min_length=1, max_length=500)]


class Document(BaseModel, frozen=True):
    """A parsed file: normalized text plus provenance."""

    filename: str = Field(min_length=1, max_length=255)
    kind: DocKind
    text: str = Field(min_length=1)


class Chunk(BaseModel, frozen=True):
    """A pre-storage slice of a document; DB identity is assigned at ingest."""

    ord: int = Field(ge=0)
    text: str = Field(min_length=1)
    hash: Sha256Hex


class RetrievalFilters(BaseModel, frozen=True):
    document_ids: tuple[uuid.UUID, ...] | None = None


class ScoredChunk(BaseModel, frozen=True):
    """A stored chunk returned by retrieval, with its cosine similarity."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    ord: int = Field(ge=0)
    text: str
    chunk_hash: Sha256Hex
    score: float


class ChunkingConfig(BaseModel, frozen=True, extra="forbid"):
    size: int = Field(ge=1, le=2000)
    overlap: int = Field(ge=0)

    @model_validator(mode="after")
    def _overlap_smaller_than_size(self) -> "ChunkingConfig":
        if self.overlap >= self.size:
            raise ValueError("chunking.overlap must be smaller than chunking.size")
        return self


class RetrievalConfig(BaseModel, frozen=True, extra="forbid"):
    top_k: int = Field(ge=1, le=50)
    # INERT in v1: hybrid_alpha and rerank_enabled are stored but no atom
    # implements hybrid search or reranking yet. The self-improvement loop must
    # not propose changes to inert keys (see CLAUDE.md field notes).
    hybrid_alpha: float = Field(ge=0.0, le=1.0)
    rerank_enabled: bool


class QueryConfig(BaseModel, frozen=True, extra="forbid"):
    # INERT in v1: the enabled branch of rewrite_query is only whitespace
    # normalization, not true LLM rewriting (see CLAUDE.md field notes).
    rewrite_enabled: bool


class PromptConfig(BaseModel, frozen=True, extra="forbid"):
    # Block counts are capped alongside per-block lengths: without maxItems the
    # whitelist would let a proposer grow the prompt without bound.
    system_blocks: tuple[SystemBlock, ...] = Field(min_length=1, max_length=20)
    answer_rules: tuple[Rule, ...] = Field(default=(), max_length=20)
    refusal_rules: tuple[Rule, ...] = Field(default=(), max_length=20)


class GenerationConfig(BaseModel, frozen=True, extra="forbid"):
    provider: ProviderName
    model: str = Field(min_length=1, max_length=100)
    temperature: float = Field(ge=0.0, le=1.0)


class Harness(BaseModel, frozen=True, extra="forbid"):
    """Everything the future self-improvement loop is allowed to touch — as data.

    extra="forbid" on the Harness and its five sections is the whitelist made
    executable: unknown keys are validation errors, and the derived JSON Schema
    (app/harness/harness.schema.json) inherits additionalProperties: false.
    """

    chunking: ChunkingConfig
    retrieval: RetrievalConfig
    query: QueryConfig
    prompt: PromptConfig
    generation: GenerationConfig


class Prompt(BaseModel, frozen=True):
    """A fully assembled LLM request: instructions and quoted data, separated."""

    system: str
    user: str


class Usage(BaseModel, frozen=True):
    """Token, cost, and latency accounting for one provider call."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0.0)
    latency_ms: int = Field(ge=0)


class Answer(BaseModel, frozen=True):
    text: str
    provider: ProviderName
    model: str
    usage: Usage


class Citation(BaseModel, frozen=True):
    """One [n] marker in the answer resolved to the chunk it cites."""

    marker: int = Field(ge=1)
    chunk_id: uuid.UUID
    claim: str


class CitedAnswer(BaseModel, frozen=True):
    answer: Answer
    citations: tuple[Citation, ...]


class QueryResult(BaseModel, frozen=True):
    """Full pipeline output: the cited answer plus everything it was built from."""

    cited: CitedAnswer
    chunks: tuple[ScoredChunk, ...]
    rewritten_query: str
