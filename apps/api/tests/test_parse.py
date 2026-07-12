"""parse(): bytes -> normalized Document for pdf/docx/txt/md/csv."""

from io import BytesIO

import docx
import pytest

from app.kernel.errors import ParseError, UnsupportedFormatError
from app.kernel.parse import parse


def _minimal_pdf(text: str) -> bytes:
    """A tiny valid single-page PDF with `text` in Helvetica, built byte-by-byte."""
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF"
    ).encode()
    return bytes(out)


def _docx_bytes(*paragraphs: str) -> bytes:
    buffer = BytesIO()
    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(buffer)
    return buffer.getvalue()


def test_txt_normalizes_line_endings() -> None:
    document = parse(b"alpha\r\nbeta\rgamma", "notes.txt")
    assert document.text == "alpha\nbeta\ngamma"
    assert document.kind == "txt"
    assert document.filename == "notes.txt"


def test_bom_is_stripped() -> None:
    assert parse(b"\xef\xbb\xbfhello", "a.txt").text == "hello"


def test_text_is_nfc_normalized() -> None:
    decomposed = "éclair".encode()  # NFD: 'e' + combining acute
    assert parse(decomposed, "menu.txt").text == "éclair"  # NFC: 'é'


def test_md_and_csv_kinds() -> None:
    assert parse(b"# Title", "readme.md").kind == "md"
    assert parse(b"a,b,c", "table.csv").kind == "csv"


def test_uppercase_extension_is_accepted() -> None:
    assert parse(b"shouting", "LOUD.TXT").kind == "txt"


@pytest.mark.parametrize("filename", ["sheet.xls", "archive.zip", "noextension"])
def test_unknown_extension_raises(filename: str) -> None:
    with pytest.raises(UnsupportedFormatError):
        parse(b"data", filename)


def test_invalid_utf8_raises_parse_error() -> None:
    with pytest.raises(ParseError):
        parse(b"\xff\xfe\x00bad", "broken.txt")


def test_whitespace_only_raises_parse_error() -> None:
    with pytest.raises(ParseError):
        parse(b"   \n\t  ", "empty.txt")


def test_pdf_text_is_extracted() -> None:
    document = parse(_minimal_pdf("Hello PDF"), "doc.pdf")
    assert "Hello PDF" in document.text
    assert document.kind == "pdf"


def test_docx_paragraphs_are_joined() -> None:
    document = parse(_docx_bytes("First paragraph.", "Second paragraph."), "memo.docx")
    assert document.text == "First paragraph.\nSecond paragraph."
    assert document.kind == "docx"


@pytest.mark.parametrize("filename", ["corrupt.pdf", "corrupt.docx"])
def test_corrupt_binary_raises_parse_error(filename: str) -> None:
    with pytest.raises(ParseError):
        parse(b"this is not a real file body", filename)
