"""SessionManager: several separate chats, one open at a time.

Every chat is its own SQLite file and search collection (see storage/store.py). Opening a
chat loads it from there. Nothing needs saving on a switch, because every message is saved
as it arrives.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .context_manager import ContextManager
from .files import FileManager
from .storage import L3, Store, conversations
from .storage.l3 import delete_collections
from .storage.store import DEFAULT_DATA_DIR

TITLE_CHARS = 50
NEW_CHAT = "New chat"


@dataclass
class SessionInfo:
    id: str
    title: str
    updated: datetime
    is_current: bool


class SessionManager:
    """
    build:    makes a ContextManager for one chat: build(store=..., l3=...)
    use_l3:   give every chat an L3 search index
    embedder: embedding function for L3; shared by all chats, so the model loads only once
    """

    def __init__(self, build: Callable[..., ContextManager], data_dir: str | Path = DEFAULT_DATA_DIR,
                 use_l3: bool = True, embedder: Any = None, files: FileManager | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._build = build
        self._use_l3 = use_l3
        self._embedder = embedder
        self.files = files
        self.current: ContextManager | None = None
        self.current_id: str | None = None
        with self._titles() as db:
            db.execute("CREATE TABLE IF NOT EXISTS titles (id TEXT PRIMARY KEY, title TEXT NOT NULL)")

    # ---- open and switch ----
    def create(self, title: str | None = None) -> ContextManager:
        """Start a new chat and switch to it."""
        cid = f"{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:8]}"
        manager = self._switch(cid)
        if title:
            self.rename(cid, title)
        return manager

    def open(self, cid: str) -> ContextManager:
        """Switch to a saved chat. Use the returned manager from now on: the previous one is closed."""
        if cid == self.current_id:
            return self.current
        self._check(cid)
        return self._switch(cid)

    def close(self) -> None:
        """Close the current chat. It stays saved."""
        if self.current is not None:
            self.current.close()
        self.current = self.current_id = None

    # ---- list and change ----
    def list(self) -> list[SessionInfo]:
        """All chats, most recently used first. Without a title of its own, a chat shows its first message."""
        with self._titles() as db:
            titles = dict(db.execute("SELECT id, title FROM titles"))
        found = []
        for cid in conversations(self.data_dir):
            path = self.data_dir / f"chat-{cid}.db"
            found.append(SessionInfo(cid, titles.get(cid) or self._first_message(cid, path),
                                     datetime.fromtimestamp(path.stat().st_mtime), cid == self.current_id))
        return sorted(found, key=lambda s: s.updated, reverse=True)

    def rename(self, cid: str, title: str) -> None:
        self._check(cid)
        title = " ".join(title.split())
        if not title:
            raise ValueError("a title cannot be empty")
        with self._titles() as db:
            db.execute("INSERT OR REPLACE INTO titles VALUES (?, ?)", (cid, title))

    def delete(self, cid: str, backup: bool = True) -> Path | None:
        """Remove a chat completely. Returns the backup file, if one was made.
        If the backup fails, nothing is deleted."""
        self._check(cid)
        if cid == self.current_id:
            self.close()
        with Store(cid, self.data_dir) as store:
            saved = store.backup() if backup and not store.is_empty() else None
            if self.files is not None:
                try:
                    self.files.detach_all_for_chat(cid)
                except Exception as exc:
                    raise OSError(f"could not detach library files from chat '{cid}': {exc}") from exc
            store.clear()
            if Path(store.l3_path).exists():
                delete_collections(
                    store.l3_path,
                    [store.l3_collection, store.topics_collection, store.paste_collection],
                )
        store.path.unlink()
        with self._titles() as db:
            db.execute("DELETE FROM titles WHERE id = ?", (cid,))
        return saved

    # ---- helpers ----
    def _switch(self, cid: str) -> ContextManager:
        """Open the new chat first, so that a failure leaves the current one as it was."""
        store = Store(cid, self.data_dir)
        try:
            l3 = self._make_l3(store)
            if self.files is not None:
                manager = self._build(store=store, l3=l3, files=self.files)
            else:
                manager = self._build(store=store, l3=l3)
        except BaseException:
            store.close()
            raise
        self.close()
        self.current, self.current_id = manager, cid
        return manager

    def _make_l3(self, store: Store) -> L3 | None:
        if not self._use_l3:
            return None
        l3 = L3(embedder=self._embedder, path=store.l3_path, collection=store.l3_collection)
        self._embedder = l3.embedder
        return l3

    def _check(self, cid: str) -> None:
        if cid not in conversations(self.data_dir):
            raise KeyError(f"there is no chat '{cid}'")

    def _first_message(self, cid: str, path: Path) -> str:
        if cid == self.current_id:
            pages = self.current.l1.pages() + self.current.l2.pages()
            first = min(pages, key=lambda p: p.seq, default=None)
            messages = [[m.role, m.content] for m in first.data] if first else []
        else:
            try:
                with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=0)) as db:
                    row = db.execute("SELECT messages_json FROM pages ORDER BY seq LIMIT 1").fetchone()
                messages = json.loads(row[0]) if row else []
            except (sqlite3.Error, ValueError):
                return f"{cid} (in use or damaged)"
        text = " ".join(next((c for r, c in messages if r == "user"), NEW_CHAT).split())
        return text if len(text) <= TITLE_CHARS else text[:TITLE_CHARS - 3] + "..."

    def _titles(self) -> "_TitleFile":
        return _TitleFile(self.data_dir / "titles.db")


class _TitleFile:
    """Opens the small file of chat titles for one change, then closes it."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self) -> sqlite3.Connection:
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA secure_delete = ON")
        return self.db

    def __exit__(self, kind: Any, *exc: Any) -> None:
        if kind is None:
            self.db.commit()
        self.db.close()
