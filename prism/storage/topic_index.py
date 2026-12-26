"""TopicIndex: a stored embedding of every topic card, for finding the topic a message is about.

Each topic is stored under its number. A card changes whenever its topic is summarised again,
so each embedding is stored with a fingerprint of the card it was made from. If the two no
longer match, the card is embedded again before it is used.

Only the numbers and the fingerprint are saved, not the card's text: SQLite holds the cards.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any, Iterable, Sequence

from ..deciders.laya_decider import format_topic_card
from ..models import Topic, TopicCard
from .l3 import _client

logger = logging.getLogger(__name__)


class TopicIndex:
    """Topic embeddings of one conversation.

    In memory by default. To keep them on disk next to a Store:
        TopicIndex(embedder, path=store.l3_path, collection=store.topics_collection)

    embedder: needs embed_documents(texts, titles) and embed_query(texts), like GemmaEmbedder
    """

    def __init__(self, embedder: Any, path: str | None = None, collection: str | None = None):
        if path is not None and collection is None:
            raise ValueError("an index on disk needs a collection name")
        self.embedder = embedder
        self._model = getattr(embedder, "__name__", type(embedder).__name__)
        self._client = _client(path)
        self._name = collection or f"prism_topics_{uuid.uuid4().hex}"
        self._known: dict[int, tuple[str, Any]] = {}       # {topic id: (fingerprint, unit vector)}
        self._open_collection()
        self._load()

    def __len__(self) -> int:
        return len(self._known)

    # ---- write ----
    def update(self, topics: Iterable[Topic]) -> int:
        """Embed the topics that are new or whose card changed. Returns how many there were."""
        changed = [t for t in topics if self._known.get(t.id, ("",))[0] != self._fingerprint(t.card)]
        if not changed:
            return 0
        vectors = self._unit(self.embedder.embed_documents([format_topic_card(t.card) for t in changed],
                                                           [t.card.label for t in changed]))
        prints = [self._fingerprint(t.card) for t in changed]
        self._known.update({t.id: (p, v) for t, p, v in zip(changed, prints, vectors)})
        try:
            self._collection.upsert(
                ids=[str(t.id) for t in changed], embeddings=vectors.tolist(),
                metadatas=[{"print": p, "model": self._model} for p in prints])
        except Exception as exc:
            # The search still works from memory. After a restart the fingerprint shows what is missing.
            logger.warning("topic embeddings were not saved: %s", exc)
        return len(changed)

    def sync(self, topics: Iterable[Topic]) -> int:
        """Make the index hold exactly these topics. Returns how many were embedded."""
        topics = list(topics)
        gone = set(self._known) - {t.id for t in topics}
        if gone:
            self._collection.delete(ids=[str(tid) for tid in sorted(gone)])
            for tid in gone:
                del self._known[tid]
        return self.update(topics)

    def clear(self) -> None:
        """Forget every topic."""
        self._known = {}
        self._client.delete_collection(self._name)
        self._open_collection()

    # ---- read ----
    def search(self, message: str, topics: Sequence[Topic]) -> dict[int, float]:
        """{topic id: cosine similarity of its card to the message}. Outdated embeddings are renewed first."""
        if not topics:
            return {}
        import numpy as np

        self.update(topics)
        query = self._unit(self.embedder.embed_query([message]))[0]
        scores = np.stack([self._known[t.id][1] for t in topics]) @ query
        return {t.id: float(s) for t, s in zip(topics, scores)}

    def closest(self, message: str, texts: Sequence[str]) -> float:
        """Highest similarity of the message to any of these texts, which are not stored."""
        query = self._unit(self.embedder.embed_query([message]))[0]
        return float((self._unit(self.embedder.embed_documents(texts)) @ query).max())

    # ---- helpers ----
    def _open_collection(self) -> None:
        self._collection = self._client.get_or_create_collection(
            name=self._name, metadata={"hnsw:space": "cosine"}, embedding_function=None)

    def _load(self) -> None:
        data = self._collection.get(include=["metadatas", "embeddings"])
        if any(m["model"] != self._model for m in data["metadatas"]):
            self.clear()                           # embeddings of different models can't be compared
        elif data["ids"]:
            self._known = {int(tid): (m["print"], v) for tid, m, v in
                           zip(data["ids"], data["metadatas"], self._unit(data["embeddings"]))}

    def _fingerprint(self, card: TopicCard) -> str:
        """Changes when the card's text or the embedding model changes."""
        return hashlib.sha256("\0".join([self._model, card.label, format_topic_card(card)])
                              .encode("utf-8", "replace")).hexdigest()

    @staticmethod
    def _unit(vectors: Any) -> Any:
        import numpy as np

        vectors = np.asarray(vectors, dtype=float)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
