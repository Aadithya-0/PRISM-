"""L3: a search index over the original text of closed pages.

L3 holds copies. Pages themselves live only in L1 or L2, so L3 is not a StorageProtocol
layer and never appears in the page table.

Chroma stores the chunks, but scores are computed here against every chunk. Chroma's own
search is approximate and sometimes leaves out a matching page. One conversation is small
enough for an exact search.
"""
from __future__ import annotations

import uuid
from typing import Any, Callable, Iterable, Sequence

from ..models import Message, PageBlock

Embedder = Callable[[Sequence[str]], Sequence[Sequence[float]]]

MAX_QUERY_CHARS = 1000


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


class L3:
    """In-memory Chroma index. Each instance has its own collection, so conversations never mix."""

    def __init__(self, embedder: Embedder | None = None, chunk_size: int = 400, chunk_overlap: int = 80):
        if not 0 <= chunk_overlap < chunk_size // 2:
            raise ValueError("need 0 <= chunk_overlap < chunk_size / 2")
        self.chunk_size, self.chunk_overlap = chunk_size, chunk_overlap
        try:
            import numpy
            import chromadb
            from chromadb.config import Settings

            if embedder is None:
                from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

                embedder = DefaultEmbeddingFunction()          # all-MiniLM-L6-v2, runs locally
            client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
            self._collection = client.create_collection(
                name=f"prism_l3_{uuid.uuid4().hex}",
                metadata={"hnsw:space": "cosine"},
                embedding_function=None,                       # we always pass embeddings ourselves
            )
        except ImportError as exc:
            raise L3Error("Install chromadb to use L3.") from exc
        self._np = numpy
        self._embedder = embedder
        self._index: tuple[Any, Any] | None = None             # (page seq, unit vector) of every chunk
        self._last_query: tuple[str, list[list[float]]] | None = None

    # ---- write ----
    def add(self, page: PageBlock) -> None:
        """Index a closed page. Adding the same page again changes nothing."""
        if page.is_open:
            raise ValueError(f"page {page.seq} is open and cannot be indexed")
        chunks = _chunk_page(page, self.chunk_size, self.chunk_overlap)
        if not chunks:
            return
        self._collection.upsert(
            ids=[f"{page.seq}-{i}" for i in range(len(chunks))],
            documents=chunks,
            metadatas=[{"seq": page.seq, "topic_id": page.topic_id} for _ in chunks],
            embeddings=self._embed(chunks),
        )
        self._index = None

    # ---- read ----
    def search(self, query: str, min_score: float, limit: int = 10) -> list[tuple[int, float]]:
        """Up to `limit` pages scoring at least min_score: [(seq, score)], best first.
        A page's score is the cosine similarity of its best chunk."""
        best = self._page_scores(query)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1], -kv[0]))
        return [(seq, score) for seq, score in ranked if score >= min_score][:limit]

    def rank(self, query: str, seqs: Iterable[int]) -> list[int]:
        """Order the given pages by similarity to the query. Pages not indexed go last, newest first."""
        seqs = sorted(set(seqs), reverse=True)
        best = self._page_scores(query) if len(seqs) > 1 else {}
        return sorted(seqs, key=lambda s: -best.get(s, -1.0))

    def has(self, seq: int) -> bool:
        return bool(self._collection.get(where={"seq": seq}, limit=1, include=[])["ids"])

    # ---- helpers ----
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
            # The embedding model reads about 256 tokens, so a long query is searched in pieces.
            pieces = [query]
            if len(query) > MAX_QUERY_CHARS:
                step = self.chunk_size - self.chunk_overlap
                pieces = [query[i:i + self.chunk_size] for i in range(0, len(query) - self.chunk_overlap, step)]
            self._last_query = (query, self._embed(pieces))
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
