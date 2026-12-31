"""Document readers and section splitting for PRISM L4.

Each reader returns a list of (text, location) pairs. Sections are split around
~800 characters and never cross a page, heading, or sheet boundary.

Phase 3 adds Word, Excel/CSV, and scanned PDF readers by registering new
extensions in READERS without modifying callers.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, Sequence

DEFAULT_SECTION_CHARS = 800
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_UNSUPPORTED_LEGACY = {
    ".doc": "Old .doc files are not supported. Save the file as .docx and try again.",
    ".xls": "Old .xls files are not supported. Save the file as .xlsx and try again.",
}

MAX_TEXT_FILE_BYTES = 50 * 1024 * 1024
MAX_CSV_FILE_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_ZIP_BYTES = 200 * 1024 * 1024


class ReaderError(RuntimeError):
    """Raised when a document cannot be read or contains no usable text."""


class DocumentReader(Protocol):
    def __call__(self, path: Path) -> list[tuple[str, str]]:
        ...


READERS: dict[str, DocumentReader] = {}


def register_reader(extensions: Iterable[str], reader: DocumentReader) -> None:
    """Register a reader callable for one or more file extensions (e.g. '.pdf')."""
    for ext in extensions:
        READERS[ext.lower()] = reader


def _check_zip_size(path: Path, label: str) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            total = sum(info.file_size for info in archive.infolist())
            if total > MAX_UNCOMPRESSED_ZIP_BYTES:
                raise ReaderError(
                    f"Archive expands beyond the {MAX_UNCOMPRESSED_ZIP_BYTES // 1024 // 1024} MB limit: {path.name}"
                )
    except ReaderError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise ReaderError(f"Could not read {label} {path.name}: {exc}") from exc


def supported_extensions() -> tuple[str, ...]:
    """Sorted tuple of currently supported file extensions."""
    return tuple(sorted(READERS))


def decode_text(raw: bytes) -> str:
    """Decode text bytes using UTF-8 (with BOM), falling back to CP1252 then Latin-1."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_pdf(path: Path) -> list[tuple[str, str]]:
    """Read PDF text by page and mark pages that need background OCR."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ReaderError("Install pypdf to read PDF files.") from exc

    try:
        reader = PdfReader(str(path))
        if getattr(reader, "is_encrypted", False):
            # Try empty password (some PDFs are marked encrypted with no user password).
            try:
                unlocked = reader.decrypt("")
            except Exception:
                unlocked = 0
            if not unlocked:
                raise ReaderError(f"Password-protected PDF cannot be read: {path.name}")
        pieces: list[tuple[str, str]] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pieces.append((text, f"page {idx}"))
            else:
                pieces.append(("", f"page {idx} (scanned)"))
    except ReaderError:
        raise
    except Exception as exc:
        raise ReaderError(f"Could not read PDF {path.name}: {exc}") from exc

    if not pieces:
        raise ReaderError(f"PDF contains no pages: {path.name}")
    return pieces


def read_docx(path: Path) -> list[tuple[str, str]]:
    """Read Word paragraphs and table rows, retaining heading paths as locations."""
    _check_zip_size(path, "Word document")
    try:
        from docx import Document
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise ReaderError("Install python-docx to read .docx files.") from exc

    try:
        document = Document(str(path))
        headings: list[tuple[int, str]] = []
        pieces: list[tuple[str, str]] = []
        table_number = 0
        for block in document.element.body.iterchildren():
            if isinstance(block, CT_P):
                paragraph = Paragraph(block, document)
                text = paragraph.text.strip()
                if not text:
                    continue
                match = re.fullmatch(r"heading\s+(\d+)", paragraph.style.name, re.IGNORECASE)
                if match:
                    level = int(match.group(1))
                    while headings and headings[-1][0] >= level:
                        headings.pop()
                    headings.append((level, text))
                location = " > ".join(title for _, title in headings) or "Document"
                pieces.append((text, location))
            elif isinstance(block, CT_Tbl):
                table_number += 1
                table = Table(block, document)
                parent = " > ".join(title for _, title in headings)
                table_location = f"{parent} > Table {table_number}".strip(" >")
                for row_number, row in enumerate(table.rows, start=1):
                    values = [" ".join(cell.text.split()) for cell in row.cells]
                    text = " | ".join(values).strip(" |")
                    if text:
                        pieces.append((text, f"{table_location}, row {row_number}"))
    except Exception as exc:
        raise ReaderError(f"Could not read Word document {path.name}: {exc}") from exc

    if not pieces:
        raise ReaderError(f"No extractable text found in Word document {path.name}.")
    return pieces


def _column_names(values: Sequence[Any]) -> list[str]:
    return [
        str(value).strip() if value is not None and str(value).strip() else f"Column {idx}"
        for idx, value in enumerate(values, start=1)
    ]


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value).strip()


def _spreadsheet_pieces(
    sheet_name: str,
    headers: Sequence[str],
    rows: Iterable[tuple[int, Sequence[Any]]],
) -> list[tuple[str, str]]:
    """Group rows into bounded pieces, repeating column names on every row."""
    pieces: list[tuple[str, str]] = []
    buffered: list[tuple[int, str]] = []
    buffered_chars = 0

    def flush() -> None:
        nonlocal buffered_chars
        if buffered:
            first, last = buffered[0][0], buffered[-1][0]
            body = "\n".join(text for _, text in buffered)
            pieces.append((body, f"{sheet_name}, rows {first}-{last}"))
            buffered.clear()
            buffered_chars = 0

    for row_number, values in rows:
        cells = [_cell_text(value) for value in values]
        if not any(cells):
            continue
        width = max(len(headers), len(cells))
        row_text = " | ".join(
            f"{headers[idx] if idx < len(headers) else f'Column {idx + 1}'}: "
            f"{cells[idx] if idx < len(cells) else ''}"
            for idx in range(width)
        )
        if buffered and buffered_chars + len(row_text) + 1 > DEFAULT_SECTION_CHARS:
            flush()
        buffered.append((row_number, row_text))
        buffered_chars += len(row_text) + (1 if len(buffered) > 1 else 0)
    flush()
    return pieces


def read_csv(path: Path) -> list[tuple[str, str]]:
    """Read CSV rows with their column names repeated in each indexed row."""
    if path.stat().st_size > MAX_CSV_FILE_BYTES:
        raise ReaderError(
            f"CSV file exceeds the {MAX_CSV_FILE_BYTES // 1024 // 1024} MB size limit: {path.name}"
        )
    try:
        reader = csv.reader(io.StringIO(decode_text(path.read_bytes())))
        headers = next(reader, None)
        if not headers:
            raise ReaderError(f"CSV file is empty: {path.name}")
        column_names = _column_names(headers)
        rows = list(enumerate(reader, start=2))
        pieces = _spreadsheet_pieces("Sheet1", column_names, rows)
    except ReaderError:
        raise
    except (OSError, csv.Error) as exc:
        raise ReaderError(f"Could not read CSV file {path.name}: {exc}") from exc

    if not pieces:
        raise ReaderError(f"No data rows found in CSV file {path.name}.")
    return pieces


def read_xlsx(path: Path) -> list[tuple[str, str]]:
    """Read Excel worksheets as row-searchable text; this does not calculate totals."""
    _check_zip_size(path, "Excel workbook")
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ReaderError("Install openpyxl to read .xlsx files.") from exc

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        pieces: list[tuple[str, str]] = []
        try:
            for sheet in workbook.worksheets:
                rows = sheet.iter_rows(values_only=True)
                headers = next(rows, None)
                if headers is None:
                    continue
                pieces.extend(
                    _spreadsheet_pieces(
                        sheet.title,
                        _column_names(headers),
                        enumerate(rows, start=2),
                    )
                )
        finally:
            workbook.close()
    except ReaderError:
        raise
    except Exception as exc:
        raise ReaderError(f"Could not read Excel workbook {path.name}: {exc}") from exc

    if not pieces:
        raise ReaderError(f"No data rows found in Excel workbook {path.name}.")
    return pieces


def _split_by_headings(text: str) -> list[tuple[str, str]]:
    """Split markdown/heading-structured text into (body, 'H1 > H2') pieces."""
    lines = text.splitlines()
    has_heading = any(_HEADING_RE.match(line) for line in lines)
    if not has_heading:
        return []

    stack: list[tuple[int, str]] = []
    pieces: list[tuple[str, str]] = []
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        buf.clear()
        if body:
            location = " > ".join(title for _, title in stack) if stack else "intro"
            pieces.append((body, location))

    for line in lines:
        match = _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            buf.append(line.strip())
        else:
            buf.append(line)
    flush()
    return pieces


def read_text_file(path: Path) -> list[tuple[str, str]]:
    """Read a TXT or MD file, splitting by markdown headings when present."""
    if path.stat().st_size > MAX_TEXT_FILE_BYTES:
        raise ReaderError(
            f"Text file exceeds the {MAX_TEXT_FILE_BYTES // 1024 // 1024} MB size limit: {path.name}"
        )
    try:
        text = decode_text(path.read_bytes())
    except OSError as exc:
        raise ReaderError(f"Could not read {path.name}: {exc}") from exc

    if not text.strip():
        raise ReaderError(f"File is empty: {path.name}")

    headed = _split_by_headings(text)
    if headed:
        return headed

    lines = text.splitlines()
    end_line = max(1, len(lines))
    return [(text.strip(), f"lines 1-{end_line}")]


def _split_piece(text: str, location: str, target_chars: int) -> list[tuple[str, str]]:
    """Split one piece into chunks up to ~target_chars without crossing its location."""
    if target_chars <= 0:
        raise ValueError("target_chars must be positive")

    cleaned = re.sub(r"[ \t]+", " ", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not cleaned:
        return []
    if len(cleaned) <= target_chars:
        return [(cleaned, location)]

    # If the location is a whole-file line range ("lines 1-N"), compute per-chunk line ranges.
    is_line_range = bool(re.fullmatch(r"lines \d+-\d+", location))
    raw_lines = text.splitlines() if is_line_range else []

    if is_line_range and raw_lines:
        chunks: list[tuple[str, str]] = []
        start_idx = 0
        while start_idx < len(raw_lines):
            buf: list[str] = []
            buf_len = 0
            idx = start_idx
            while idx < len(raw_lines):
                line = raw_lines[idx]
                add_len = len(line) + (1 if buf else 0)
                if buf and buf_len + add_len > target_chars:
                    break
                buf.append(line)
                buf_len += add_len
                idx += 1
            body = "\n".join(buf).strip()
            if len(body) > target_chars:
                # Single very long line: split on whitespace/sentence boundaries.
                for part in _split_long_span(body, target_chars):
                    chunks.append((part, f"lines {start_idx + 1}-{idx}"))
            elif body:
                chunks.append((body, f"lines {start_idx + 1}-{idx}"))
            start_idx = idx
        return chunks

    return [(part, location) for part in _split_long_span(cleaned, target_chars)]


def _split_long_span(text: str, target_chars: int) -> list[str]:
    """Split a long string into chunks near target_chars, preferring paragraph/sentence/word breaks."""
    parts: list[str] = []
    start = 0
    total = len(text)
    while start < total:
        end = min(total, start + target_chars)
        if end < total:
            para = text.rfind("\n\n", start + target_chars // 2, end)
            line = text.rfind("\n", start + target_chars // 2, end)
            sent = max(text.rfind(". ", start + target_chars // 2, end),
                       text.rfind("? ", start + target_chars // 2, end),
                       text.rfind("! ", start + target_chars // 2, end))
            space = text.rfind(" ", start + target_chars // 2, end)
            if para > start:
                end = para
            elif line > start:
                end = line
            elif sent > start:
                end = sent + 1
            elif space > start:
                end = space
        chunk = text[start:end].strip()
        if chunk:
            parts.append(chunk)
        start = end
        while start < total and text[start].isspace():
            start += 1
    return parts


def split_into_sections(
    pieces: Sequence[tuple[str, str]],
    target_chars: int = DEFAULT_SECTION_CHARS,
) -> list[tuple[str, str]]:
    """Split (text, location) pieces into sections (~target_chars) never crossing boundaries."""
    sections: list[tuple[str, str]] = []
    for text, location in pieces:
        sections.extend(_split_piece(text, location, target_chars))
    return sections


def read_document(path: str | Path) -> list[tuple[str, str]]:
    """Read a supported document into (text, location) pieces using the extension registry."""
    file_path = Path(path)
    if not file_path.exists():
        raise ReaderError(f"Source file does not exist: {file_path}")
    if not file_path.is_file():
        raise ReaderError(f"Source path is not a file: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix in _UNSUPPORTED_LEGACY:
        raise ReaderError(_UNSUPPORTED_LEGACY[suffix])
    reader = READERS.get(suffix)
    if reader is None:
        raise ReaderError(f"Unsupported document type: {suffix or '(none)'}")
    return reader(file_path)


def load_source(file_path: Path) -> list[tuple[str, int | None]]:
    """Legacy adapter for LocalRAG: PDF returns (text, page_number), TXT/MD returns (text, None)."""
    if not file_path.exists():
        raise ReaderError(f"Source file does not exist: {file_path}")
    if not file_path.is_file():
        raise ReaderError(f"Source path is not a file: {file_path}")
    suffix = file_path.suffix.lower()
    try:
        if suffix == ".pdf":
            from pypdf import PdfReader

            return [
                (page.extract_text() or "", index + 1)
                for index, page in enumerate(PdfReader(str(file_path)).pages)
            ]
        if suffix in {".txt", ".md"}:
            return [(decode_text(file_path.read_bytes()), None)]
    except Exception as exc:
        raise ReaderError(f"Could not parse {file_path}: {exc}") from exc
    raise ReaderError(f"Unsupported document type: {suffix or '(none)'}")


def build_basic_card(name: str, sections: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Build a minimal no-model file card (title, headings/locations, first lines)."""
    headings: list[str] = []
    seen: set[str] = set()
    for _, loc in sections:
        if loc and loc not in seen:
            seen.add(loc)
            headings.append(loc)
            if len(headings) >= 20:
                break
    preview = ""
    if sections:
        first_lines = [line.strip() for line in sections[0][0].splitlines() if line.strip()]
        preview = " ".join(first_lines[:4])[:320]
    title = Path(name).stem
    limitations = []
    if Path(name).suffix.lower() in {".csv", ".xlsx"}:
        limitations.append("Search finds rows but cannot add them up; totals and averages are not calculated.")
    return {
        "title": title,
        "name": name,
        "headings": headings,
        "preview": preview,
        "summary": "",
        "limitations": limitations,
    }


def format_card_text(card: dict[str, Any]) -> str:
    """Render a file card dict to short plain text for prompt inclusion."""
    parts = [f"File: {card.get('name') or card.get('title', 'unknown')}"]
    summary = str(card.get("summary") or "").strip()
    if summary:
        parts.append(f"Summary: {summary}")
    limitations = card.get("limitations") or []
    if limitations:
        parts.extend(f"Note: {limitation}" for limitation in limitations)
    headings = card.get("headings") or []
    if headings:
        parts.append("Sections: " + ", ".join(str(h) for h in headings[:12]))
    preview = str(card.get("preview") or "").strip()
    if preview:
        parts.append(f"Opening: {preview}")
    return "\n".join(parts)


register_reader([".pdf"], read_pdf)
register_reader([".txt", ".md"], read_text_file)
register_reader([".docx"], read_docx)
register_reader([".xlsx"], read_xlsx)
register_reader([".csv"], read_csv)

__all__ = [
    "DEFAULT_SECTION_CHARS",
    "DocumentReader",
    "READERS",
    "ReaderError",
    "build_basic_card",
    "decode_text",
    "format_card_text",
    "load_source",
    "read_document",
    "read_docx",
    "read_csv",
    "read_pdf",
    "read_text_file",
    "read_xlsx",
    "register_reader",
    "split_into_sections",
    "supported_extensions",
]
