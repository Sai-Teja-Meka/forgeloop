"""Deterministic fakes implementing the kernel ports, for hermetic tests."""

import hashlib
import math
import uuid
from collections.abc import Sequence
from typing import Any

from app.kernel.types import (
    Answer,
    Harness,
    Prompt,
    ProviderName,
    RetrievalFilters,
    ScoredChunk,
    Usage,
    Vector,
)

DIM = 384


def make_harness(**overrides: Any) -> Harness:
    """A valid Harness in the exact shape the YAML mode templates use."""
    base: dict[str, Any] = {
        "chunking": {"size": 300, "overlap": 50},
        "retrieval": {"top_k": 5, "hybrid_alpha": 0.0, "rerank_enabled": False},
        "query": {"rewrite_enabled": False},
        "prompt": {
            "system_blocks": ["You are a careful assistant."],
            "answer_rules": ["Answer only from the retrieved data."],
            "refusal_rules": ["If the data lacks the answer, say you do not know."],
        },
        "generation": {"provider": "ollama", "model": "llama3.2", "temperature": 0.1},
    }
    base.update(overrides)
    return Harness.model_validate(base)


def make_scored_chunk(
    *,
    ord_: int = 0,
    text: str = "chunk text",
    score: float = 0.9,
    chunk_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
) -> ScoredChunk:
    return ScoredChunk(
        chunk_id=chunk_id or uuid.uuid4(),
        document_id=document_id or uuid.uuid4(),
        ord=ord_,
        text=text,
        chunk_hash=hashlib.sha256(text.encode()).hexdigest(),
        score=score,
    )


class FakeEmbedder:
    """sha256-derived unit vectors: equal texts always embed identically."""

    def __init__(self, dim: int = DIM) -> None:
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    async def embed(self, texts: Sequence[str]) -> list[Vector]:
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> Vector:
        raw: list[float] = []
        counter = 0
        while len(raw) < self._dim:
            digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
            raw.extend(byte / 127.5 - 1.0 for byte in digest)
            counter += 1
        vec = raw[: self._dim]
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


class FakeProvider:
    """Echoes a canned reply; records every call for assertions."""

    def __init__(self, reply: str = "It is so [1].", *, name: ProviderName = "ollama") -> None:
        self.reply = reply
        self._name: ProviderName = name
        self.calls: list[dict[str, Any]] = []

    @property
    def name(self) -> ProviderName:
        return self._name

    async def complete(
        self, prompt: Prompt, *, model: str, temperature: float, max_tokens: int
    ) -> Answer:
        self.calls.append(
            {"prompt": prompt, "model": model, "temperature": temperature, "max_tokens": max_tokens}
        )
        return Answer(
            text=self.reply,
            provider=self._name,
            model=model,
            usage=Usage(input_tokens=10, output_tokens=20, cost_usd=0.0, latency_ms=5),
        )


class FakeVectorSearch:
    """Returns pre-built rows as-is; records search arguments."""

    def __init__(self, rows: Sequence[ScoredChunk] = ()) -> None:
        self.rows = list(rows)
        self.calls: list[dict[str, Any]] = []

    async def search(
        self,
        workspace_id: uuid.UUID,
        query_vec: Vector,
        top_k: int,
        filters: RetrievalFilters,
    ) -> list[ScoredChunk]:
        self.calls.append(
            {
                "workspace_id": workspace_id,
                "query_vec": query_vec,
                "top_k": top_k,
                "filters": filters,
            }
        )
        return list(self.rows)


class FakeBlobStore:
    """Dict-backed content-addressed blob store."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()
        self.blobs[key] = data
        return key

    async def get(self, key: str) -> bytes:
        return self.blobs[key]


class InlineEnqueuer:
    """Runs ingest jobs synchronously in-process.

    Keeps API tests on the single session event loop (no live arq worker) and
    exercises the real run_ingest flow. Works because the upload route commits
    the document row before enqueueing.
    """

    def __init__(self, blob: FakeBlobStore, embedder: FakeEmbedder) -> None:
        self.blob = blob
        self.embedder = embedder
        self.jobs: list[tuple[str, tuple[str, ...]]] = []

    async def enqueue(self, job: str, *args: str) -> None:
        # Imported lazily so kernel-only test runs never touch the db module.
        import contextlib

        from app.db import get_sessionmaker
        from app.ingest import run_ingest
        from app.traces import TraceDraft, run_write_trace

        self.jobs.append((job, args))
        assert job in ("ingest_document", "write_trace"), f"unexpected job {job!r}"
        async with get_sessionmaker()() as session:
            # Failures record themselves (document status, loud logs); like
            # arq, the queue itself swallows the raised error.
            with contextlib.suppress(Exception):
                if job == "ingest_document":
                    await run_ingest(
                        uuid.UUID(args[0]), session=session, blob=self.blob, embedder=self.embedder
                    )
                else:
                    await run_write_trace(TraceDraft.model_validate_json(args[0]), session)
