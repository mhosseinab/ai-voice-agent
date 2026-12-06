"""Read operator-uploaded business documents as plain text.

Files are parsed, never executed or rendered. Word files are read with the
standard library (their XML text runs); PDFs use pypdf's text extraction, which
cannot recover text from scanned images.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from pathlib import PurePath
from xml.etree import ElementTree

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentError(ValueError):
    """A user-facing reason the file could not be read."""


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 20 * 1024 * 1024:
                raise DocumentError("This Word file is too large to read.")
            root = ElementTree.fromstring(archive.read(info))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise DocumentError("This doesn't look like a Word (.docx) file. Older .doc files need to be saved as .docx first.") from exc
    paragraphs = []
    for paragraph in root.iter(f"{_WORD_NS}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_WORD_NS}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_WORD_NS}tab":
                parts.append("\t")
            elif node.tag in {f"{_WORD_NS}br", f"{_WORD_NS}cr"}:
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentError("This PDF is password-protected. Save an unprotected copy and try again.")
        if len(reader.pages) > 50:
            raise DocumentError("This PDF has more than 50 pages. Upload the relevant pages only.")
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise DocumentError("This PDF could not be read. Try copying its text and pasting it instead.") from exc


def extract_text(filename: str, data: bytes) -> dict:
    """Return {'title', 'text'} for a supported upload, or raise DocumentError."""
    if not data:
        raise DocumentError("This file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError("Files can be at most 5 MB.")
    name = PurePath(filename or "Document").name[:160] or "Document"
    suffix = PurePath(name).suffix.lower()
    if suffix in {".txt", ".md", ".markdown", ".json", ".csv"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DocumentError("This text file isn't UTF-8. Save it as UTF-8 and try again.") from exc
    elif suffix == ".docx":
        text = _docx(data)
    elif suffix == ".pdf":
        text = _pdf(data)
    else:
        raise DocumentError("Use a Word (.docx), PDF, or text (.txt, .md, .json, .csv) file.")
    text = _clean(text)
    if not text:
        raise DocumentError("No readable text was found. Scanned PDFs contain pictures of text; paste the text instead.")
    title = PurePath(name).stem.replace("_", " ").strip() or "Document"
    return {"title": title[:160], "text": text}
