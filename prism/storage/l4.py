"""Persistent ChromaDB storage for the Level 4 document store.

Supports both:
- the legacy LocalRAG interface (source_path metadata + approximate query), and
- the shared L4 library collection keyed by file_id / section_id with a single
  write lock for background indexing and exact-search embedding retrieval.
"""
from __future__ import annotations

import threading
from typing import Any, Sequence


class L4StorageError(RuntimeError):
    """Raised when the L4 ChromaDB store cannot be used."""


CHROMA_WRITE_LOCK = threading.RLock()


class L4:
    """Local persistent vector storage for document chunks / sections."""

    def __init__(self, persist_directory: str, collection_name: str):
        self._lock = CHROMA_WRITE_LOCK
        self.persist_directory = persist_directory
        self.collection_name = collection_name
        try:
            import chromadb
            from chromadb.config import Settings

            self._client = chromadb.PersistentClient(
                path=persist_directory,
                settings=Settings(anonymized_telemetry=False),
            )
            self.collection = self._open_collection()
            if (self.collection.metadata or {}).get("hnsw:space") != "cosine":
                raise L4StorageError(
                    f"Collection {collection_name!r} is not configured for cosine similarity."
                )
        except ImportError as exc:
            raise L4StorageError("Install chromadb to use the L4 vector store.") from exc
        except L4StorageError:
            raise
        except Exception as exc:
            raise L4StorageError(f"Could not initialize ChromaDB: {exc}") from exc

    def _open_collection(self) -> Any:
        with CHROMA_WRITE_LOCK:
            return self._client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
                embedding_function=None,
            )

    # ---- legacy LocalRAG methods (keyed by source_path) ----
    def upsert(
        self,
        ids: Sequence[str],
        documents: Sequence[str],
        metadatas: Sequence[dict[str, Any]],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        with self._lock:
            self.collection.upsert(
                ids=list(ids),
                documents=list(documents),
                metadatas=list(metadatas),
                embeddings=[list(embedding) for embedding in embeddings],
            )

    def remove_stale(self, source_path: str, current_ids: set[str]) -> None:
        with self._lock:
            existing = self.collection.get(where={"source_path": source_path}, include=["metadatas"])
            stale_ids = [item_id for item_id in existing.get("ids", []) if item_id not in current_ids]
            if stale_ids:
                self.collection.delete(ids=stale_ids)

    def query(self, embedding: Sequence[float], top_k: int) -> dict[str, Any]:
        with self._lock:
            return self.collection.query(
                query_embeddings=[list(embedding)],
                n_results=top_k,
                include=["documents", "metadatas", "distances"],
            )

    # ---- shared library collection methods (keyed by file_id / section_id) ----
    def upsert_sections(
        self,
        ids: Sequence[str],
        documents: Sequence[str],
        metadatas: Sequence[dict[str, Any]],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        """Upsert library section embeddings. Every metadata entry must carry file_id and section_id."""
        if not ids:
            return
        for meta in metadatas:
            if "file_id" not in meta or "section_id" not in meta:
                raise ValueError("library section metadata must include 'file_id' and 'section_id'")
        with self._lock:
            self.collection.upsert(
                ids=list(ids),
                documents=list(documents),
                metadatas=list(metadatas),
                embeddings=[[float(x) for x in embedding] for embedding in embeddings],
            )

    def delete_file(self, file_id: str) -> None:
        """Delete all section embeddings belonging to file_id."""
        with self._lock:
            self.collection.delete(where={"file_id": file_id})

    def get_file_embeddings(self, file_ids: Sequence[str]) -> tuple[list[str], list[dict[str, Any]], list[list[float]]]:
        """Return (section_ids, metadatas, embeddings) for all embedded sections of the given file_ids."""
        unique = list(dict.fromkeys(file_ids))
        if not unique:
            return [], [], []
        where: dict[str, Any] = {"file_id": unique[0]} if len(unique) == 1 else {"file_id": {"$in": unique}}
        with self._lock:
            data = self.collection.get(where=where, include=["metadatas", "embeddings"])
        ids = list(data.get("ids") or [])
        metas = list(data.get("metadatas") or [])
        raw_embs = data.get("embeddings")
        embs = [list(e) for e in raw_embs] if raw_embs is not None else []
        return ids, metas, embs

    def count(self) -> int:
        with self._lock:
            return int(self.collection.count())

    def clear_collection(self) -> None:
        """Delete and recreate the library collection (used for rebuilds)."""
        with self._lock:
            self._client.delete_collection(self.collection_name)
            self.collection = self._open_collection()
