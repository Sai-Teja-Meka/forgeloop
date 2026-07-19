"""Upload abuse guards: trust content, never extensions.

Runs BEFORE anything touches the blob store or the kernel parser, on both
ingestion doors (multipart upload and from-url fetch). Three guards:

1. MIME sniffing — magic bytes decide the kind; an extension that disagrees
   with the content is a 415, not a parse attempt.
2. Decompression-bomb guard — docx is a zip; the zip DIRECTORY's declared
   uncompressed sizes and compression ratios are checked before python-docx
   inflates anything.
3. PDF page cap — pypdf counts pages up front; a million-page document is
   denied before chunking multiplies it.

The kernel parser stays pure: these are perimeter checks, not parsing.
"""

import zipfile
from io import BytesIO

import pypdf

# Uncompressed payload a docx may declare, and the max ratio any single
# member may claim - 10 MiB of zeroes compresses ~1000:1, real documents ~10:1.
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 100.0

MAX_PDF_PAGES = 500


class UploadRejectedError(ValueError):
    """The content failed a perimeter guard; message is user-facing."""


def _sniff_zip_kind(data: bytes) -> str:
    """A PK archive is docx only if it carries the OOXML content-types entry."""
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile as exc:
        raise UploadRejectedError("file looks like a zip but cannot be read") from exc
    if "[Content_Types].xml" in names:
        return "docx"
    raise UploadRejectedError("zip archives are not a supported document type")


def sniff_kind(data: bytes) -> str:
    """The content's ACTUAL kind, from magic bytes: pdf | docx | text."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return _sniff_zip_kind(data)
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UploadRejectedError(
            "content is neither PDF, docx, nor UTF-8 text"
        ) from exc
    return "text"


_TEXT_KINDS = frozenset({"txt", "md", "csv"})


def guard_upload(data: bytes, claimed_kind: str) -> None:
    """Raise UploadRejectedError unless the bytes are safe AND match the claim."""
    actual = sniff_kind(data)
    matches = (
        (actual == "pdf" and claimed_kind == "pdf")
        or (actual == "docx" and claimed_kind == "docx")
        or (actual == "text" and claimed_kind in _TEXT_KINDS)
    )
    if not matches:
        raise UploadRejectedError(
            f"content does not match its extension: file claims '{claimed_kind}' "
            f"but the bytes are {actual}"
        )
    if actual == "docx":
        _guard_docx_bomb(data)
    elif actual == "pdf":
        _guard_pdf_pages(data)


def _guard_docx_bomb(data: bytes) -> None:
    with zipfile.ZipFile(BytesIO(data)) as archive:
        total_uncompressed = 0
        for info in archive.infolist():
            total_uncompressed += info.file_size
            compressed = max(1, info.compress_size)
            if info.file_size / compressed > MAX_DOCX_COMPRESSION_RATIO:
                raise UploadRejectedError(
                    "docx member compresses suspiciously well; rejecting as a "
                    "decompression bomb"
                )
        if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise UploadRejectedError(
                f"docx declares {total_uncompressed} uncompressed bytes; the cap is "
                f"{MAX_DOCX_UNCOMPRESSED_BYTES}"
            )


def _guard_pdf_pages(data: bytes) -> None:
    try:
        page_count = len(pypdf.PdfReader(BytesIO(data)).pages)
    except Exception as exc:  # pypdf raises a small zoo; all mean "not parseable"
        raise UploadRejectedError("PDF cannot be read") from exc
    if page_count > MAX_PDF_PAGES:
        raise UploadRejectedError(
            f"PDF has {page_count} pages; the cap is {MAX_PDF_PAGES}"
        )
