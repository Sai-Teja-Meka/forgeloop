"""run_ingest(): blob -> parse -> chunk -> embed -> pgvector rows, with status tracking."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.harness.service import activate_version, create_version, seed_harness_v1
from app.ingest import run_ingest
from app.kernel import chunk as kernel_chunk
from app.kernel import parse as kernel_parse
from app.kernel.errors import ParseError
from app.kernel.types import ChunkingConfig
from app.models import Chunk, Document, Organization, Workspace
from app.modes import load_mode
from tests.fakes import FakeBlobStore, FakeEmbedder

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


async def _seed_document(blob: FakeBlobStore, data: bytes, filename: str) -> uuid.UUID:
    """Create org + workspace + pending document the way the upload route does."""
    key = await blob.put(data)
    async with get_sessionmaker()() as session:
        org_id = f"org_{uuid.uuid4().hex[:12]}"
        session.add(Organization(id=org_id))
        workspace = Workspace(org_id=org_id, name="ingest test", mode="docs_qa")
        session.add(workspace)
        await session.flush()
        await seed_harness_v1(session, workspace)
        document = Document(
            workspace_id=workspace.id,
            filename=filename,
            kind=filename.rsplit(".", 1)[-1],
            blob_key=key,
            status="pending",
        )
        session.add(document)
        await session.commit()
        return document.id


async def test_happy_path_writes_chunks_and_marks_ready() -> None:
    blob = FakeBlobStore()
    data = (CORPUS / "aurora_station.md").read_bytes()
    document_id = await _seed_document(blob, data, "aurora_station.md")

    async with get_sessionmaker()() as session:
        await run_ingest(document_id, session=session, blob=blob, embedder=FakeEmbedder())

    async with get_sessionmaker()() as session:
        document = (
            (await session.execute(select(Document).where(Document.id == document_id)))
            .scalars()
            .one()
        )
        rows = (
            (
                await session.execute(
                    select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.ord)
                )
            )
            .scalars()
            .all()
        )

    harness = load_mode("docs_qa")
    expected = kernel_chunk(
        kernel_parse(data, "aurora_station.md"), harness.chunking.size, harness.chunking.overlap
    )
    assert document.status == "ready"
    assert document.error is None
    assert document.chunk_count == len(expected) == len(rows)
    assert [r.ord for r in rows] == list(range(len(rows)))
    assert [r.chunk_hash for r in rows] == [c.hash for c in expected]
    # Tenancy is denormalized onto every chunk row.
    assert all(r.workspace_id == document.workspace_id for r in rows)


async def test_failure_marks_failed_records_error_and_reraises() -> None:
    blob = FakeBlobStore()
    document_id = await _seed_document(blob, b"\xff\xfe broken utf8", "broken.txt")

    async with get_sessionmaker()() as session:
        with pytest.raises(ParseError):
            await run_ingest(document_id, session=session, blob=blob, embedder=FakeEmbedder())

    async with get_sessionmaker()() as session:
        document = (
            (await session.execute(select(Document).where(Document.id == document_id)))
            .scalars()
            .one()
        )
        chunk_rows = (
            (await session.execute(select(Chunk).where(Chunk.document_id == document_id)))
            .scalars()
            .all()
        )
    assert document.status == "failed"
    assert document.error is not None and "UTF-8" in document.error
    assert chunk_rows == []


async def test_ingest_chunks_with_the_active_harness_not_the_template() -> None:
    """Chunking follows the ACTIVE harness version; otherwise chunking.* would
    be de-facto inert for the self-improvement loop."""
    blob = FakeBlobStore()
    data = (CORPUS / "aurora_station.md").read_bytes()
    document_id = await _seed_document(blob, data, "aurora_station.md")

    async with get_sessionmaker()() as session:
        document = (
            (await session.execute(select(Document).where(Document.id == document_id)))
            .scalars()
            .one()
        )
        workspace = (
            (
                await session.execute(
                    select(Workspace).where(Workspace.id == document.workspace_id)
                )
            )
            .scalars()
            .one()
        )
        template = load_mode("docs_qa")
        assert template.chunking != ChunkingConfig(size=120, overlap=0)
        v2 = template.model_copy(update={"chunking": ChunkingConfig(size=120, overlap=0)})
        row = await create_version(session, workspace, v2, created_by="user", comment=None)
        await activate_version(session, workspace, row.version)
        await session.commit()

    async with get_sessionmaker()() as session:
        await run_ingest(document_id, session=session, blob=blob, embedder=FakeEmbedder())

    async with get_sessionmaker()() as session:
        hashes = (
            (
                await session.execute(
                    select(Chunk.chunk_hash)
                    .where(Chunk.document_id == document_id)
                    .order_by(Chunk.ord)
                )
            )
            .scalars()
            .all()
        )
    expected = kernel_chunk(kernel_parse(data, "aurora_station.md"), 120, 0)
    assert list(hashes) == [c.hash for c in expected]


async def test_missing_document_is_an_idempotent_noop() -> None:
    async with get_sessionmaker()() as session:
        await run_ingest(
            uuid.uuid4(), session=session, blob=FakeBlobStore(), embedder=FakeEmbedder()
        )  # must not raise


class _ReadyLogBoom:
    """Logger whose sink fails exactly on the post-commit ingest.ready line."""

    def info(self, event: str, **kwargs: object) -> None:
        if event == "ingest.ready":
            raise RuntimeError("log sink unavailable")

    def warning(self, event: str, **kwargs: object) -> None:
        pass

    def error(self, event: str, **kwargs: object) -> None:
        pass


async def test_post_commit_failure_never_remarks_ready_document_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression (6455478): once the ready-commit lands, a late failure such as
    a broken log sink must surface to the caller without flipping the document
    back to failed or touching its committed chunks."""
    blob = FakeBlobStore()
    data = (CORPUS / "aurora_station.md").read_bytes()
    document_id = await _seed_document(blob, data, "aurora_station.md")
    monkeypatch.setattr("app.ingest.log", _ReadyLogBoom())

    async with get_sessionmaker()() as session:
        with pytest.raises(RuntimeError, match="log sink unavailable"):
            await run_ingest(document_id, session=session, blob=blob, embedder=FakeEmbedder())

    async with get_sessionmaker()() as session:
        document = (
            (await session.execute(select(Document).where(Document.id == document_id)))
            .scalars()
            .one()
        )
        chunk_rows = (
            (await session.execute(select(Chunk).where(Chunk.document_id == document_id)))
            .scalars()
            .all()
        )
    assert document.status == "ready"
    assert document.error is None
    assert document.chunk_count == len(chunk_rows) > 0
