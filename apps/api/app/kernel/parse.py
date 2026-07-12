"""parse(): file bytes -> a normalized Document.

pypdf and python-docx are the ONLY sanctioned direct third-party imports in
kernel/ (pure bytes->text transforms — see CLAUDE.md field notes). Everything
else must come in through ports.
"""

import unicodedata
from io import BytesIO
from pathlib import PurePath
from typing import cast

import docx
import pypdf

from .errors import ParseError, UnsupportedFormatError
from .types import DocKind, Document

_KINDS: frozenset[str] = frozenset({"pdf", "docx", "txt", "md", "csv"})


def parse(data: bytes, filename: str) -> Document:
    suffix = PurePath(filename).suffix.lower().lstrip(".")
    if suffix not in _KINDS:
        raise UnsupportedFormatError(f"unsupported file type: {filename!r}")
    kind = cast(DocKind, suffix)

    if kind == "pdf":
        raw = _pdf_text(data)
    elif kind == "docx":
        raw = _docx_text(data)
    else:
        try:
            raw = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ParseError(f"{filename!r} is not valid UTF-8") from exc

    text = _normalize(raw)
    if not text.strip():
        raise ParseError(f"{filename!r} contains no extractable text")
    return Document(filename=filename, kind=kind, text=text)


def _pdf_text(data: bytes) -> str:
    try:
        reader = pypdf.PdfReader(BytesIO(data))
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise ParseError(f"failed to read pdf: {exc}") from exc


def _docx_text(data: bytes) -> str:
    try:
        document = docx.Document(BytesIO(data))
        return "\n".join(paragraph.text for paragraph in document.paragraphs)
    except Exception as exc:
        raise ParseError(f"failed to read docx: {exc}") from exc


def _normalize(raw: str) -> str:
    """BOM-strip, CRLF/CR -> LF, NFC — the base of chunk-hash determinism."""
    text = raw.lstrip("﻿")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text)
