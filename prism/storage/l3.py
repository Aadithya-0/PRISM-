"""L3: a search index over the original text of closed pages.

L3 holds copies. Pages themselves live only in L1 or L2, so L3 is not a StorageProtocol
layer and never appears in the page table.

Chroma stores the chunks, but scores are computed here against every chunk. Chroma's own
search is approximate and sometimes leaves out a matching page. One conversation is small
enough for an exact search.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..models import Message, PageBlock
from .l4 import CHROMA_WRITE_LOCK

Embedder = Callable[[Sequence[str]], Sequence[Sequence[float]]]

MAX_QUERY_CHARS = 1000
logger = logging.getLogger(__name__)


class L3Error(RuntimeError):
    """Raised when the L3 index cannot be used."""


def _exchanges(messages: Iterable[Message]) -> list[list[Message]]:
    """Group each user message with the replies after it, so short answers keep their question."""
    groups: list[list[Message]] = []
    for m in messages:
        if m.role == "user" or not groups:
            groups.append([])
        groups[-1].append(m)
    return groups


def _chunk_page(page: PageBlock, size: int, overlap: int) -> list[str]:
    """Split a page into overlapping pieces. Every piece starts with the role that is speaking."""
    chunks: list[str] = []
    for group in _exchanges(page.data):
        text, starts = "", []                      # starts: (position, role) of each message
        for m in group:
            text += "\n" if text else ""
            starts.append((len(text), m.role))
            text += f"{m.role}: {m.content}"
        start = 0
        while True:
            end = min(len(text), start + size)
            if end < len(text):                    # prefer to cut at a space
                space = text.rfind(" ", start + size // 2, end)
                end = space if space > 0 else end
            position, role = [s for s in starts if s[0] <= start][-1]
            prefix = "" if position == start else f"{role}: "
            chunks.append(prefix + text[start:end].strip())
            if end == len(text):
                break
            start = end - overlap
    return chunks


def _client(path: str | None) -> Any:
    try:
        import chromadb
        from chromadb.config import Settings
    except ImportError as exc:
        raise L3Error("Install chromadb to use L3.") from exc
    settings = Settings(anonymized_telemetry=False)
    if path is None:
        return chromadb.EphemeralClient(settings=settings)
    return chromadb.PersistentClient(path=path, settings=settings)


def _wipe_deleted_text(path: str) -> None:
    """Chroma's file keeps the text of deleted entries in unused space. Rewrite it without them."""
    db = sqlite3.connect(Path(path) / "chroma.sqlite3", timeout=2)
    try:
        db.execute("VACUUM")
    except sqlite3.Error as exc:
        logger.warning("deleted text may still be in %s: %s", path, exc)
    finally:
        db.close()


def delete_collections(path: str, names: Iterable[str]) -> None:
    """Delete the search copies of the given conversations."""
    client = _client(path)
    existing = {getattr(c, "name", c) for c in client.list_collections()}
    with CHROMA_WRITE_LOCK:
        for name in existing & set(names):
            client.delete_collection(name)
        _wipe_deleted_text(path)


class L3:
    """Chroma index of one conversation. Each conversation has its own collection, so they never mix.

    In memory by default. To keep the index on disk next to a Store:
        L3(path=store.l3_path, collection=store.l3_collection)
    The default embedder is MiniLM. EmbeddingGemma finds more: L3(embedder=GemmaEmbedder())
    """

    def __init__(self, embedder: Embedder | None = None, chunk_size: int = 400, chunk_overlap: int = 80,
                 path: str | None = None, collection: str | None = None):
        if not 0 <= chunk_overlap < chunk_size // 2:
            raise ValueError("need 0 <= chunk_overlap < chunk_size / 2")
        self.chunk_size, self.chunk_overlap = chunk_size, chunk_overlap
        if path is not None and collection is None:
            raise ValueError("an index on disk needs a collection name")
        self._client, self._path = _client(path), path
        try:
            import numpy

            if embedder is None:
                from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

                embedder = DefaultEmbeddingFunction()          # all-MiniLM-L6-v2, runs locally
        except ImportError as exc:
            raise L3Error("Install chromadb to use L3.") from exc
        self._np = numpy
        self._embedder = self.embedder = embedder
        self._name = collection or f"prism_l3_{uuid.uuid4().hex}"
        self._open_collection()
        self._index: tuple[Any, Any] | None = None             # (page seq, unit vector) of every chunk
        self._last_query: tuple[str, list[list[float]]] | None = None

    def _open_collection(self) -> None:
        with CHROMA_WRITE_LOCK:
            self._collection = self._client.get_or_create_collection(
                name=self._name,
                metadata={"hnsw:space": "cosine"},
                embedding_function=None,                       # we always pass embeddings ourselves
            )

    # ---- write ----
    def add(self, page: PageBlock, *, store_documents: bool = True) -> None:
        """Index a closed page. Adding the same page again changes nothing."""
        if page.is_open:
            raise ValueError(f"page {page.seq} is open and cannot be indexed")
        chunks = _chunk_page(page, self.chunk_size, self.chunk_overlap)
        if not chunks:
            return
        embeddings = self._embed(chunks)
        with CHROMA_WRITE_LOCK:
            self._collection.upsert(
                ids=[f"{page.seq}-{i}" for i in range(len(chunks))],
                documents=chunks if store_documents else ["" for _ in chunks],
                metadatas=[{"seq": page.seq, "topic_id": page.topic_id, "print": self._fingerprint(chunks)}
                           for _ in chunks],
                embeddings=embeddings,
            )
        self._index = None

    def clear(self) -> None:
        """Forget every page."""
        with CHROMA_WRITE_LOCK:
            self._client.delete_collection(self._name)
            self._index = None
            self._open_collection()
            if self._path is not None:
                _wipe_deleted_text(self._path)

    def sync(self, pages: Iterable[PageBlock]) -> int:
        """Make the index match the closed pages given. Returns how many pages were added.

        Normally only missing pages are embedded. If the index holds anything else, such as
        pages from before a reset or from another embedding model, it is rebuilt.
        """
        closed = [p for p in pages if not p.is_open]
        want = {p.seq: self._fingerprint(_chunk_page(p, self.chunk_size, self.chunk_overlap)) for p in closed}
        have = {(m["seq"], m.get("print")) for m in self._collection.get(include=["metadatas"])["metadatas"]}
        if not have <= set(want.items()):
            self.clear()
            have = set()
        missing = [p for p in closed if p.data and (p.seq, want[p.seq]) not in have]
        for p in missing:
            self.add(p)
        return len(missing)

    # ---- read ----
    def search(self, query: str, min_score: float, limit: int = 10) -> list[tuple[int, float]]:
        """Up to `limit` pages scoring at least min_score: [(seq, score)], best first.
        A page's score is the cosine similarity of its best chunk."""
        best = self._page_scores(query)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1], -kv[0]))
        return [(seq, score) for seq, score in ranked if score >= min_score][:limit]

    def search_chunks(
        self,
        query: str,
        min_score: float,
        limit: int = 10,
    ) -> list[tuple[int, str, float]]:
        """Return matching indexed chunks as (page seq, text, cosine score), best first."""
        if not query.strip() or limit <= 0:
            return []
        data = self._collection.get(include=["documents", "metadatas", "embeddings"])
        if not data["ids"] or data["embeddings"] is None or len(data["embeddings"]) == 0:
            return []

        query_parts = [query]
        if len(query) > MAX_QUERY_CHARS:
            step = self.chunk_size - self.chunk_overlap
            query_parts = [
                query[i:i + self.chunk_size]
                for i in range(0, len(query) - self.chunk_overlap, step)
            ]
        embed = getattr(self._embedder, "embed_query", self._embedder)
        query_vectors = self._np.asarray(embed(query_parts), dtype=float)
        if query_vectors.ndim == 1:
            query_vectors = query_vectors.reshape(1, -1)
        vectors = self._np.asarray(data["embeddings"], dtype=float)
        if vectors.ndim != 2 or vectors.shape[1] != query_vectors.shape[1]:
            return []
        scores = (self._unit(vectors) @ self._unit(query_vectors).T).max(axis=1)
        rows = [
            (int(metadata["seq"]), document, float(score))
            for metadata, document, score in zip(data["metadatas"], data["documents"], scores)
            if document is not None and float(score) >= min_score
        ]
        rows.sort(key=lambda item: (-item[2], item[0], item[1]))
        return rows[:limit]

    def rank(self, query: str, seqs: Iterable[int]) -> list[int]:
        """Order the given pages by similarity to the query. Pages not indexed go last, newest first."""
        seqs = sorted(set(seqs), reverse=True)
        best = self._page_scores(query) if len(seqs) > 1 else {}
        return sorted(seqs, key=lambda s: -best.get(s, -1.0))

    def has(self, seq: int) -> bool:
        return bool(self._collection.get(where={"seq": seq}, limit=1, include=[])["ids"])

    # ---- helpers ----
    def _fingerprint(self, chunks: list[str]) -> str:
        """Changes when the text or the embedding model changes."""
        model = getattr(self._embedder, "__name__", type(self._embedder).__name__)
        return hashlib.sha256("\0".join([model, *chunks]).encode("utf-8", "replace")).hexdigest()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in vector] for vector in self._embedder(texts)]

    def _page_scores(self, query: str) -> dict[int, float]:
        """{seq: cosine similarity of the page's best chunk} for every indexed page."""
        np = self._np
        if self._index is None:
            data = self._collection.get(include=["metadatas", "embeddings"])
            if not data["ids"]:
                return {}
            seqs = np.array([m["seq"] for m in data["metadatas"]])
            self._index = (seqs, self._unit(np.asarray(data["embeddings"], dtype=float)))
        if self._last_query is None or self._last_query[0] != query:
            # MiniLM reads about 256 tokens, so a long query is searched in pieces.
            pieces = [query]
            if len(query) > MAX_QUERY_CHARS:
                step = self.chunk_size - self.chunk_overlap
                pieces = [query[i:i + self.chunk_size] for i in range(0, len(query) - self.chunk_overlap, step)]
            # Some models, such as EmbeddingGemma, embed a question differently from a document.
            embed = getattr(self._embedder, "embed_query", self._embedder)
            self._last_query = (query, [[float(x) for x in vector] for vector in embed(pieces)])
        seqs, vectors = self._index
        # a chunk's score is its best match with any piece of the query
        scores = (vectors @ self._unit(np.asarray(self._last_query[1], dtype=float)).T).max(axis=1)
        best: dict[int, float] = {}
        for seq, score in zip(seqs.tolist(), scores.tolist()):
            best[seq] = max(score, best.get(seq, -1.0))
        return best

    def _unit(self, vectors: Any) -> Any:
        norms = self._np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / self._np.maximum(norms, 1e-12)
