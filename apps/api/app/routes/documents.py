"""Workspace document upload, listing, and ingestion-status polling."""

import uuid
from datetime import datetime
from pathlib import PurePath
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.db import SessionDep
from app.deps import BlobStoreDep, EnqueuerDep, UrlFetcherDep
from app.fetchguard import FetchRejectedError
from app.models import Document
from app.tenancy import WorkspaceDep
from app.uploads import UploadRejectedError, guard_upload

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["documents"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_SUFFIXES = frozenset({".pdf", ".docx", ".txt", ".md", ".csv"})


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    filename: str
    kind: str
    status: str
    error: str | None
    chunk_count: int
    created_at: datetime


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    workspace: WorkspaceDep,
    session: SessionDep,
    blob: BlobStoreDep,
    queue: EnqueuerDep,
    file: UploadFile,
) -> DocumentOut:
    filename = file.filename or ""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"unsupported file type {suffix or '(none)'!r}; "
            "allowed: pdf, docx, txt, md, csv",
        )
    data = await file.read()
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="file exceeds 10 MiB")
    return await _store_and_enqueue(session, blob, queue, workspace.id, filename, suffix, data)


async def _store_and_enqueue(
    session: SessionDep,
    blob: BlobStoreDep,
    queue: EnqueuerDep,
    workspace_id: uuid.UUID,
    filename: str,
    suffix: str,
    data: bytes,
) -> "DocumentOut":
    """Both ingestion doors (multipart, from-url) share the guard + persist +
    commit-before-enqueue path."""
    try:
        # Content over extension: sniffing, bomb guard, and page cap all run
        # before the blob store or the parser ever see the bytes.
        guard_upload(data, suffix.lstrip("."))
    except UploadRejectedError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc

    key = await blob.put(data)
    document = Document(
        workspace_id=workspace_id,
        filename=filename,
        kind=suffix.lstrip("."),
        blob_key=key,
        status="pending",
    )
    session.add(document)
    await session.flush()
    # Deliberate commit BEFORE enqueue (the session dep normally commits at
    # request end): a worker may pick the job up within milliseconds and must
    # see the row. Do not "clean this up" to flush-only.
    await session.commit()
    await queue.enqueue("ingest_document", str(document.id))
    return DocumentOut.model_validate(document)


class FromUrlIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


@router.post("/from-url", status_code=status.HTTP_202_ACCEPTED)
async def ingest_document_from_url(
    body: FromUrlIn,
    workspace: WorkspaceDep,
    session: SessionDep,
    blob: BlobStoreDep,
    queue: EnqueuerDep,
    fetch: UrlFetcherDep,
) -> DocumentOut:
    """Fetch a document from a URL (news mode) behind the SSRF guard, then run
    it through the same abuse guards and ingestion path as an upload."""
    filename = PurePath(urlparse(body.url).path).name or "document"
    suffix = PurePath(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"URL path has no supported document extension (got {suffix or '(none)'!r})",
        )
    try:
        data = await fetch(body.url)
    except FetchRejectedError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="fetched content is empty")
    return await _store_and_enqueue(session, blob, queue, workspace.id, filename, suffix, data)


@router.get("")
async def list_documents(workspace: WorkspaceDep, session: SessionDep) -> list[DocumentOut]:
    stmt = (
        select(Document)
        .where(Document.workspace_id == workspace.id)
        .order_by(Document.created_at, Document.id)
    )
    documents = (await session.execute(stmt)).scalars().all()
    return [DocumentOut.model_validate(d) for d in documents]


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID, workspace: WorkspaceDep, session: SessionDep
) -> DocumentOut:
    stmt = select(Document).where(
        Document.id == document_id, Document.workspace_id == workspace.id
    )
    document = (await session.execute(stmt)).scalar_one_or_none()
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Document not found")
    return DocumentOut.model_validate(document)
