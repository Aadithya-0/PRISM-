"""Store: saves one conversation to SQLite so that a crash loses nothing.

SQLite is the master copy of pages, topics and cards. L3 only holds search copies and can
always be rebuilt from here. Files, all under data_dir:

    chat-<conversation_id>.db    one per conversation
    l3_chroma/                   search index, one collection per conversation
    backups/                     copies made before a reset
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from ..models import Message, PageBlock, Topic, TopicCard

DEFAULT_DATA_DIR = ".prism/memory"
SCHEMA_VERSION = 1
_ID = re.compile(r"[a-z0-9]([a-z0-9_-]{0,48}[a-z0-9])?")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    seq INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL, type TEXT NOT NULL,
    messages_json TEXT NOT NULL, is_open INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY, card_json TEXT NOT NULL, page_seqs_json TEXT NOT NULL, is_open INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class StoreError(RuntimeError):
    """Raised when a saved conversation cannot be opened or used."""


class Store:
    """The saved copy of one conversation. Only one program can have it open at a time."""

    def __init__(self, conversation_id: str, data_dir: str | Path = DEFAULT_DATA_DIR):
        if not _ID.fullmatch(conversation_id):
            raise ValueError("conversation_id may use a-z, 0-9, - and _ (at most 50 characters, "
                             "starting and ending with a letter or digit)")
        self.conversation_id = conversation_id
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / f"chat-{conversation_id}.db"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._saved_pages: dict[int, tuple] = {}       # what the file already holds
        self._saved_topics: dict[int, tuple] = {}
        self._saved_meta: dict[str, Any] = {}
        self._db = sqlite3.connect(self.path, timeout=1, isolation_level=None, check_same_thread=False)
        try:
            self._db.execute("PRAGMA locking_mode = EXCLUSIVE")
            self._db.execute("PRAGMA secure_delete = ON")   # cleared chats do not linger in the file
            self._db.execute("BEGIN EXCLUSIVE")
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise StoreError(f"{self.path} was saved by a different version of PRISM ({version})")
            for statement in _SCHEMA.split(";"):
                self._db.execute(statement)
            if version != SCHEMA_VERSION:              # opening a chat must not count as changing it
                self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self._db.execute("COMMIT")
        except sqlite3.Error as exc:
            self._db.close()
            hint = "it is open in another program" if "locked" in str(exc) else str(exc)
            raise StoreError(f"cannot open conversation '{conversation_id}': {hint}") from exc
        except StoreError:
            self._db.close()
            raise

    # ---- where L3 keeps this conversation ----
    @property
    def l3_path(self) -> str:
        return str(self.data_dir / "l3_chroma")

    @property
    def l3_collection(self) -> str:
        return f"l3-{self.conversation_id}"

    # ---- write ----
    @property
    def topics_collection(self) -> str:
        """Collection name for TopicIndex."""
        return f"topics-{self.conversation_id}"

    def save(self, pages: Iterable[PageBlock], topics: Iterable[Topic], meta: dict[str, Any]) -> None:
        """Write everything that changed since the last save, all or nothing."""
        new_pages, new_topics = {}, {}
        for p in pages:
            mark = self._page_mark(p)
            if self._saved_pages.get(p.seq) != mark:
                new_pages[p.seq] = (mark, p)
        for t in topics:
            row = self._topic_row(t)
            if self._saved_topics.get(t.id) != row:
                new_topics[t.id] = row
        if not new_pages and not new_topics and meta == self._saved_meta:
            return
        with self._transaction():
            self._db.executemany(
                "INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?, ?)",
                [(p.seq, p.topic_id, p.type, json.dumps([[m.role, m.content] for m in p.data]), int(p.is_open))
                 for _, p in new_pages.values()])
            self._db.executemany("INSERT OR REPLACE INTO topics VALUES (?, ?, ?, ?)",
                                 [(tid, *row) for tid, row in new_topics.items()])
            self._db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                                 [(k, json.dumps(v)) for k, v in meta.items()])
        self._saved_pages.update({seq: mark for seq, (mark, _) in new_pages.items()})
        self._saved_topics.update(new_topics)
        self._saved_meta = dict(meta)

    def clear(self) -> None:
        """Forget the whole conversation, all or nothing."""
        with self._transaction():
            for table in ("pages", "topics", "meta"):
                self._db.execute(f"DELETE FROM {table}")
        self._saved_pages, self._saved_topics, self._saved_meta = {}, {}, {}

    @staticmethod
    def _page_mark(p: PageBlock) -> tuple:
        return len(p.data), p.is_open                  # pages only ever grow, then close

    @staticmethod
    def _topic_row(t: Topic) -> tuple:
        return json.dumps(asdict(t.card)), json.dumps(t.page_seqs), int(t.is_open)

    # ---- read ----
    def load(self) -> tuple[list[PageBlock], list[Topic], dict[str, Any]]:
        """(pages by seq, topics by id, meta). All empty for a new conversation."""
        try:
            pages = [PageBlock(seq, tid, [Message(r, c) for r, c in json.loads(data)], kind, bool(is_open))
                     for seq, tid, kind, data, is_open in self._db.execute(
                         "SELECT seq, topic_id, type, messages_json, is_open FROM pages ORDER BY seq")]
            topics = [Topic(tid, TopicCard(**json.loads(card)), json.loads(seqs), bool(is_open))
                      for tid, card, seqs, is_open in self._db.execute(
                          "SELECT id, card_json, page_seqs_json, is_open FROM topics ORDER BY id")]
            meta = {k: json.loads(v) for k, v in self._db.execute("SELECT key, value FROM meta")}
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise StoreError(f"{self.path} is damaged: {exc}") from exc
        self._saved_pages = {p.seq: self._page_mark(p) for p in pages}
        self._saved_topics = {t.id: self._topic_row(t) for t in topics}
        self._saved_meta = dict(meta)
        return pages, topics, meta

    def is_empty(self) -> bool:
        return self._db.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0

    def backup(self) -> Path:
        """Copy the conversation to backups/ and return the new file."""
        folder = self.data_dir / "backups"
        folder.mkdir(exist_ok=True)
        target = folder / f"chat-{self.conversation_id}-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        copy = sqlite3.connect(target)
        try:
            self._db.backup(copy)
        finally:
            copy.close()
        return target

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _transaction(self) -> "_Transaction":
        return _Transaction(self._db)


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


def conversations(data_dir: str | Path = DEFAULT_DATA_DIR) -> list[str]:
    """IDs of all saved conversations."""
    return sorted(p.stem.removeprefix("chat-") for p in Path(data_dir).glob("chat-*.db"))


def reset_all(data_dir: str | Path = DEFAULT_DATA_DIR, backup: bool = True, skip: Iterable[str] = ()) -> list[Path]:
    """Clear every saved conversation except those in `skip`. Returns the backup files.

    Nothing is cleared unless every conversation could be opened and backed up.
    """
    from .l3 import delete_collections

    stores: list[Store] = []
    try:
        for cid in conversations(data_dir):
            if cid not in set(skip):
                stores.append(Store(cid, data_dir))
        saved = [s.backup() for s in stores if not s.is_empty()] if backup else []
        for s in stores:
            s.clear()
        if stores and Path(stores[0].l3_path).exists():
            delete_collections(stores[0].l3_path, [name for s in stores for name in (s.l3_collection, s.topics_collection)])
        return saved
    finally:
        for s in stores:
            s.close()
