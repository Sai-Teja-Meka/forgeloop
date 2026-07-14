"""Ingestion: blob -> parse -> chunk -> embed -> pgvector rows.

run_ingest holds all the logic and is directly testable; ingest_document is
the thin arq task shell that assembles real dependencies (the composition
root — one of the few places allowed to call get_settings()).
"""

import uuid
from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.blob import BlobStore, LocalBlobStore
from app.db import get_sessionmaker
from app.harness.service import load_active_harness
from app.kernel import chunk as kernel_chunk
from app.kernel import embed as kernel_embed
from app.kernel import parse as kernel_parse
from app.kernel.ports import Embedder
from app.models import Chunk as ChunkRow
from app.models import Document as DocumentRow
from app.models import Workspace
from app.settings import get_settings

log = structlog.get_logger()


async def run_ingest(
    document_id: uuid.UUID,
    *,
    session: AsyncSession,
    blob: BlobStore,
    embedder: Embedder,
) -> None:
    document = (
        (await session.execute(select(DocumentRow).where(DocumentRow.id == document_id)))
        .scalars()
        .one_or_none()
    )
    if document is None:
        # Idempotent: a re-delivered job for a deleted document is not an error.
        log.warning("ingest.document_missing", document_id=str(document_id))
        return

    workspace = (
        (await session.execute(select(Workspace).where(Workspace.id == document.workspace_id)))
        .scalars()
        .one()
    )

    try:
        document.status = "processing"
        await session.commit()  # visible to status polls before the slow work starts

        # The ACTIVE harness drives chunking — reading the mode template here
        # would make chunking.* de-facto inert for the self-improvement loop.
        harness, _ = await load_active_harness(session, workspace)
        data = await blob.get(document.blob_key)
        parsed = kernel_parse(data, document.filename)
        chunks = kernel_chunk(parsed, harness.chunking.size, harness.chunking.overlap)
        vectors = await kernel_embed([c.text for c in chunks], embedder)

        session.add_all(
            ChunkRow(
                workspace_id=document.workspace_id,
                document_id=document.id,
                ord=piece.ord,
                text=piece.text,
                chunk_hash=piece.hash,
                embedding=vector,
            )
            for piece, vector in zip(chunks, vectors, strict=True)
        )
        document.status = "ready"
        document.chunk_count = len(chunks)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        await session.execute(
            update(DocumentRow)
            .where(DocumentRow.id == document_id)
            .values(status="failed", error=str(exc)[:500])
        )
        await session.commit()
        log.error("ingest.failed", document_id=str(document_id), error=str(exc))
        raise
    # Outside the try: once the ready-commit landed, nothing (not even a
    # failing log write) may re-mark this document as failed.
    log.info("ingest.ready", document_id=str(document.id), chunks=len(chunks))


async def ingest_document(ctx: dict[str, Any], document_id: str) -> str:
    """arq task: ingest one uploaded document."""
    # Lazy import: fastembed (and its onnxruntime) should load only in
    # processes that actually embed, not on every `import app.ingest`.
    from app.adapters.embedder import FastembedEmbedder

    settings = get_settings()
    async with get_sessionmaker()() as session:
        await run_ingest(
            uuid.UUID(document_id),
            session=session,
            blob=LocalBlobStore(settings.blob_dir),
            embedder=FastembedEmbedder(),
        )
    return "ok"
