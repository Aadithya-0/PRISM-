"""Shared L4 document library backed by SQLite (library.db).

SQLite is the master copy of files, sections, and chat attachments. Chroma holds
rebuildable embeddings keyed by file_id and section_id.

Every write runs inside an explicit transaction. WAL mode with a busy timeout
allows the background embedding worker thread to open its own connection and
update progress safely alongside reads from the main thread.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Sequence

from .store import DEFAULT_DATA_DIR

DEFAULT_LIBRARY_DB = "library.db"
HASH_CHUNK_BYTES = 65536
MAX_EMBED_ATTEMPTS = 3
VALID_STATUSES = ("pending", "embedding", "ready", "failed")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    file_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    file_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    source_path TEXT,
    card_json TEXT NOT NULL,
    status TEXT NOT NULL,
    embedded_sections INTEGER NOT NULL DEFAULT 0,
    embed_attempts INTEGER NOT NULL DEFAULT 0,
    embedding_model TEXT,
    total_sections INTEGER NOT NULL DEFAULT 0,
    ocr_pages_json TEXT NOT NULL DEFAULT '[]',
    ocr_pages_total INTEGER NOT NULL DEFAULT 0,
    ocr_pages_done INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stat_cache (
    source_path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    file_id TEXT NOT NULL REFERENCES files(file_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sections (
    section_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    location TEXT NOT NULL,
    text TEXT NOT NULL,
    UNIQUE(file_id, position)
);
CREATE TABLE IF NOT EXISTS attachments (
    chat_id TEXT NOT NULL,
    file_id TEXT NOT NULL REFERENCES files(file_id) ON DELETE CASCADE,
    attached_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, file_id)
);
CREATE INDEX IF NOT EXISTS idx_sections_file ON sections(file_id, position);
CREATE INDEX IF NOT EXISTS idx_attachments_chat ON attachments(chat_id);
"""


@dataclass(frozen=True)
class FileRecord:
    file_id: str
    name: str
    file_type: str
    size: int
    mtime_ns: int
    source_path: str | None
    card: dict[str, Any]
    status: str
    embedded_sections: int
    embed_attempts: int
    embedding_model: str | None
    total_sections: int
    error: str | None
    created_at: str
    ocr_pages: tuple[int, ...] = ()
    ocr_pages_total: int = 0
    ocr_pages_done: int = 0


@dataclass(frozen=True)
class SectionRecord:
    section_id: str
    file_id: str
    position: int
    location: str
    text: str


def sha256_file(path: str | Path, chunk_bytes: int = HASH_CHUNK_BYTES) -> str:
    """Stream-hash a file without loading it all into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_bytes)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class _Transaction:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def __enter__(self) -> None:
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind: Any, *exc: Any) -> None:
        if kind is None:
            self.db.execute("COMMIT")
        elif self.db.in_transaction:
            self.db.execute("ROLLBACK")


class LibraryStore:
    """SQLite store for the shared L4 document library.

    Safe to construct one instance per thread pointing at the same library.db.
    """

    def __init__(self, path: str | Path = Path(DEFAULT_DATA_DIR) / DEFAULT_LIBRARY_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.execute("PRAGMA secure_delete = ON")
        try:
            journal_mode = self._db.execute("PRAGMA journal_mode = WAL").fetchone()
        except sqlite3.Error as exc:
            self._db.close()
            raise RuntimeError(f"Could not enable WAL for library database {self.path}: {exc}") from exc
        if journal_mode is None or journal_mode[0].lower() != "wal":
            self._db.close()
            actual = journal_mode[0] if journal_mode else "unknown"
            raise RuntimeError(
                f"Library database {self.path} requires WAL mode, but SQLite selected {actual!r}"
            )
        with self._tx():
            for stmt in _SCHEMA.split(";"):
                s = stmt.strip()
                if s:
                    self._db.execute(s)
            columns = {row["name"] for row in self._db.execute("PRAGMA table_info(files)")}
            if "embed_attempts" not in columns:
                self._db.execute(
                    "ALTER TABLE files ADD COLUMN embed_attempts INTEGER NOT NULL DEFAULT 0"
                )
            if "embedding_model" not in columns:
                self._db.execute("ALTER TABLE files ADD COLUMN embedding_model TEXT")
            for name, declaration in (
                ("ocr_pages_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("ocr_pages_total", "INTEGER NOT NULL DEFAULT 0"),
                ("ocr_pages_done", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    self._db.execute(f"ALTER TABLE files ADD COLUMN {name} {declaration}")

    def _tx(self) -> _Transaction:
        return _Transaction(self._db)

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "LibraryStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---- row converters ----
    @staticmethod
    def _to_file(row: sqlite3.Row) -> FileRecord:
        return FileRecord(
            file_id=row["file_id"],
            name=row["name"],
            file_type=row["file_type"],
            size=row["size"],
            mtime_ns=row["mtime_ns"],
            source_path=row["source_path"],
            card=json.loads(row["card_json"]),
            status=row["status"],
            embedded_sections=row["embedded_sections"],
            embed_attempts=row["embed_attempts"],
            embedding_model=row["embedding_model"],
            total_sections=row["total_sections"],
            error=row["error"],
            created_at=row["created_at"],
            ocr_pages=tuple(json.loads(row["ocr_pages_json"])),
            ocr_pages_total=row["ocr_pages_total"],
            ocr_pages_done=row["ocr_pages_done"],
        )

    @staticmethod
    def _to_section(row: sqlite3.Row) -> SectionRecord:
        return SectionRecord(
            section_id=row["section_id"],
            file_id=row["file_id"],
            position=row["position"],
            location=row["location"],
            text=row["text"],
        )

    # ---- cache & dedupe ----
    def lookup_stat_cache(self, source_path: str, size: int, mtime_ns: int) -> FileRecord | None:
        row = self._db.execute(
            """
            SELECT f.* FROM stat_cache c
            JOIN files f ON f.file_id = c.file_id
            WHERE c.source_path = ? AND c.size = ? AND c.mtime_ns = ?
            """,
            (source_path, size, mtime_ns),
        ).fetchone()
        return self._to_file(row) if row else None

    def update_stat_cache(self, source_path: str, size: int, mtime_ns: int, file_id: str) -> None:
        with self._tx():
            self._db.execute(
                "INSERT OR REPLACE INTO stat_cache (source_path, size, mtime_ns, file_id) VALUES (?, ?, ?, ?)",
                (source_path, size, mtime_ns, file_id),
            )

    # ---- files & sections ----
    def add_file(
        self,
        *,
        file_id: str,
        name: str,
        file_type: str,
        size: int,
        mtime_ns: int,
        source_path: str | None,
        card: dict[str, Any],
        sections: Sequence[tuple[str, str]],
        ocr_pages: Sequence[int] = (),
        chat_id: str | None = None,
    ) -> tuple[FileRecord, bool]:
        """Insert a file and its sections atomically. If file_id exists, dedupes and returns (record, False)."""
        now = datetime.now(UTC).isoformat()
        with self._tx():
            existing = self._db.execute("SELECT * FROM files WHERE file_id = ?", (file_id,)).fetchone()
            created = existing is None
            if created:
                self._db.execute(
                    """
                    INSERT INTO files (
                        file_id, name, file_type, size, mtime_ns, source_path,
                        card_json, status, embedded_sections, total_sections,
                        ocr_pages_json, ocr_pages_total, ocr_pages_done, error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, 0, NULL, ?)
                    """,
                    (
                        file_id,
                        name,
                        file_type,
                        size,
                        mtime_ns,
                        source_path,
                        json.dumps(card),
                        len(sections),
                        json.dumps(list(ocr_pages)),
                        len(ocr_pages),
                        now,
                    ),
                )
                self._db.executemany(
                    "INSERT INTO sections (section_id, file_id, position, location, text) VALUES (?, ?, ?, ?, ?)",
                    [
                        (f"{file_id}:{pos}", file_id, pos, loc, text)
                        for pos, (text, loc) in enumerate(sections)
                    ],
                )
            if source_path is not None:
                self._db.execute(
                    "INSERT OR REPLACE INTO stat_cache (source_path, size, mtime_ns, file_id) VALUES (?, ?, ?, ?)",
                    (source_path, size, mtime_ns, file_id),
                )
            if chat_id is not None:
                self._db.execute(
                    "INSERT OR REPLACE INTO attachments (chat_id, file_id, attached_at) VALUES (?, ?, ?)",
                    (chat_id, file_id, now),
                )
            row = self._db.execute("SELECT * FROM files WHERE file_id = ?", (file_id,)).fetchone()
        return self._to_file(row), created

    def get_file(self, file_id: str) -> FileRecord | None:
        row = self._db.execute("SELECT * FROM files WHERE file_id = ?", (file_id,)).fetchone()
        return self._to_file(row) if row else None

    def list_files(self, chat_id: str | None = None) -> list[FileRecord]:
        """List library files, or only files attached to chat_id (newest attached first)."""
        if chat_id is None:
            rows = self._db.execute("SELECT * FROM files ORDER BY created_at DESC, rowid DESC").fetchall()
        else:
            rows = self._db.execute(
                """
                SELECT f.* FROM attachments a
                JOIN files f ON f.file_id = a.file_id
                WHERE a.chat_id = ?
                ORDER BY a.attached_at DESC, a.rowid DESC
                """,
                (chat_id,),
            ).fetchall()
        return [self._to_file(r) for r in rows]

    def find_file(self, ref: str, chat_id: str | None = None) -> FileRecord | None:
        """Find a file by id, id prefix, filename, or stem. Prefers files attached to chat_id."""
        needle = ref.strip()
        if not needle:
            return None
        needle_lower = needle.lower()
        candidates = self.list_files(chat_id=chat_id) if chat_id is not None else self.list_files()
        for f in candidates:
            if f.file_id == needle or f.file_id.startswith(needle_lower):
                return f
        for f in candidates:
            if f.name.lower() == needle_lower:
                return f
        for f in candidates:
            if Path(f.name).stem.lower() == needle_lower:
                return f
        return None

    def list_pending_files(self) -> list[FileRecord]:
        """Files that are pending, interrupted, or failed with attempts remaining."""
        rows = self._db.execute(
            """
            SELECT * FROM files
            WHERE status IN ('pending', 'embedding')
               OR (status = 'failed' AND embed_attempts < ?)
            ORDER BY created_at ASC
            """,
            (MAX_EMBED_ATTEMPTS,),
        ).fetchall()
        return [self._to_file(r) for r in rows]

    def get_sections(self, file_id: str, start: int = 0, limit: int | None = None) -> list[SectionRecord]:
        if limit is None:
            rows = self._db.execute(
                "SELECT * FROM sections WHERE file_id = ? AND position >= ? ORDER BY position ASC",
                (file_id, start),
            ).fetchall()
        else:
            rows = self._db.execute(
                "SELECT * FROM sections WHERE file_id = ? AND position >= ? ORDER BY position ASC LIMIT ?",
                (file_id, start, limit),
            ).fetchall()
        return [self._to_section(r) for r in rows]

    def get_section(self, section_id: str) -> SectionRecord | None:
        row = self._db.execute("SELECT * FROM sections WHERE section_id = ?", (section_id,)).fetchone()
        return self._to_section(row) if row else None

    def complete_ocr_page(
        self,
        file_id: str,
        page_number: int,
        sections: Sequence[tuple[str, str]],
    ) -> FileRecord:
        """Persist one OCR page and its sections atomically, making the page resumable."""
        with self._tx():
            row = self._db.execute(
                "SELECT * FROM files WHERE file_id = ?",
                (file_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown file id: {file_id}")
            pending_pages = list(json.loads(row["ocr_pages_json"]))
            if page_number not in pending_pages:
                raise ValueError(f"OCR page {page_number} is not pending for {file_id}")

            position = int(row["total_sections"])
            self._db.executemany(
                """
                INSERT INTO sections (section_id, file_id, position, location, text)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (f"{file_id}:{position + offset}", file_id, position + offset, location, text)
                    for offset, (text, location) in enumerate(sections)
                ],
            )
            pending_pages.remove(page_number)
            self._db.execute(
                """
                UPDATE files
                SET ocr_pages_json = ?, ocr_pages_done = ocr_pages_done + 1,
                    total_sections = ?
                WHERE file_id = ?
                """,
                (json.dumps(pending_pages), position + len(sections), file_id),
            )
            updated = self._db.execute(
                "SELECT * FROM files WHERE file_id = ?",
                (file_id,),
            ).fetchone()
        return self._to_file(updated)

    def get_sections_by_ids(self, section_ids: Sequence[str]) -> dict[str, SectionRecord]:
        if not section_ids:
            return {}
        found: dict[str, SectionRecord] = {}
        for start in range(0, len(section_ids), 900):
            batch = section_ids[start:start + 900]
            placeholders = ",".join("?" for _ in batch)
            rows = self._db.execute(
                f"SELECT * FROM sections WHERE section_id IN ({placeholders})",
                tuple(batch),
            ).fetchall()
            found.update({r["section_id"]: self._to_section(r) for r in rows})
        return found

    # ---- status & card ----
    def update_status(
        self,
        file_id: str,
        status: str,
        *,
        embedded_sections: int | None = None,
        embed_attempts: int | None = None,
        embedding_model: str | None = None,
        error: str | None = None,
    ) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid status: {status!r}")
        if embed_attempts is not None and embed_attempts < 0:
            raise ValueError("embed_attempts must be non-negative")
        with self._tx():
            assignments = ["status = ?", "error = ?"]
            values: list[Any] = [status, error]
            if embedded_sections is not None:
                assignments.append("embedded_sections = ?")
                values.append(embedded_sections)
            if embed_attempts is not None:
                assignments.append("embed_attempts = ?")
                values.append(embed_attempts)
            if embedding_model is not None:
                assignments.append("embedding_model = ?")
                values.append(embedding_model)
            values.append(file_id)
            self._db.execute(
                f"UPDATE files SET {', '.join(assignments)} WHERE file_id = ?",
                values,
            )

    def update_card(self, file_id: str, card: dict[str, Any]) -> None:
        with self._tx():
            self._db.execute(
                "UPDATE files SET card_json = ? WHERE file_id = ?",
                (json.dumps(card), file_id),
            )

    # ---- attachments & deletion ----
    def attach(self, chat_id: str, file_id: str) -> None:
        now = datetime.now(UTC).isoformat()
        with self._tx():
            self._db.execute(
                "INSERT OR REPLACE INTO attachments (chat_id, file_id, attached_at) VALUES (?, ?, ?)",
                (chat_id, file_id, now),
            )

    def replace_source_attachment(
        self,
        chat_id: str,
        source_path: str,
        file_id: str,
    ) -> None:
        """Replace a chat's prior attachment from the same source path."""
        with self._tx():
            row = self._db.execute(
                "SELECT file_id FROM stat_cache WHERE source_path = ?",
                (source_path,),
            ).fetchone()
            if row is not None and row["file_id"] != file_id:
                self._db.execute(
                    "DELETE FROM attachments WHERE chat_id = ? AND file_id = ?",
                    (chat_id, row["file_id"]),
                )

    def detach(self, chat_id: str, file_id: str) -> bool:
        with self._tx():
            cur = self._db.execute(
                "DELETE FROM attachments WHERE chat_id = ? AND file_id = ?",
                (chat_id, file_id),
            )
        return cur.rowcount > 0

    def detach_all_for_chat(self, chat_id: str) -> int:
        """Remove all attachment rows for a deleted chat (keeps the library files)."""
        with self._tx():
            cur = self._db.execute("DELETE FROM attachments WHERE chat_id = ?", (chat_id,))
        return cur.rowcount

    def chats_using(self, file_id: str) -> list[str]:
        rows = self._db.execute(
            "SELECT chat_id FROM attachments WHERE file_id = ? ORDER BY chat_id ASC",
            (file_id,),
        ).fetchall()
        return [r["chat_id"] for r in rows]

    def delete_file(self, file_id: str) -> bool:
        """Delete a file, its sections, stat cache entries, and all chat attachments."""
        with self._tx():
            self._db.execute("DELETE FROM sections WHERE file_id = ?", (file_id,))
            self._db.execute("DELETE FROM attachments WHERE file_id = ?", (file_id,))
            self._db.execute("DELETE FROM stat_cache WHERE file_id = ?", (file_id,))
            cur = self._db.execute("DELETE FROM files WHERE file_id = ?", (file_id,))
        return cur.rowcount > 0


__all__ = [
    "DEFAULT_LIBRARY_DB",
    "FileRecord",
    "HASH_CHUNK_BYTES",
    "LibraryStore",
    "MAX_EMBED_ATTEMPTS",
    "SectionRecord",
    "VALID_STATUSES",
    "sha256_file",
]
