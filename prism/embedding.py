"""EmbeddingGemma: turns text into vectors, so that texts can be compared by meaning.

One instance serves topic picking and L3 search, so the model loads only once. It runs
locally on the CPU and never downloads by itself. To download it once (about 330 MB):

    python -m prism.embedding

The model has its own licence: https://ai.google.dev/gemma/terms
Why this model: research/why-gemma-search.md
"""
from __future__ import annotations

import os
from collections import OrderedDict
from typing import Any, Sequence

REPO = "onnx-community/embeddinggemma-300m-ONNX"
REVISION = "5090578d9565bb06545b4552f76e6bc2c93e4a66"      # the version used in the experiments
FILES = ("tokenizer.json", "onnx/model_quantized.onnx", "onnx/model_quantized.onnx_data")
MAX_TOKENS = 1024          # longer texts are cut; the model itself reads up to 2048
BATCH = 16
REMEMBER = 4000            # vectors kept in memory, about 3 KB each


class EmbeddingError(RuntimeError):
    """Raised when the embedding model cannot be used."""


class GemmaEmbedder:
    """Documents and questions get different prompts, as the model expects.

    Calling it embeds documents, so it can be passed to L3 like any other embedder.
    """

    model_id = f"{REPO}@{REVISION}"

    def __init__(self, threads: int = 4):
        self._threads = threads
        self._session: Any = None
        self._tokenizer: Any = None
        self._known: OrderedDict[str, Any] = OrderedDict()

    def __call__(self, texts: Sequence[str]) -> list[Any]:
        return self.embed_documents(texts)

    def embed_documents(self, texts: Sequence[str], titles: Sequence[str] | None = None) -> list[Any]:
        titles = titles if titles is not None else [""] * len(texts)
        return self._embed([f"title: {title or 'none'} | text: {text}" for title, text in zip(titles, texts, strict=True)])

    def embed_query(self, texts: Sequence[str]) -> list[Any]:
        return self._embed([f"task: search result | query: {text}" for text in texts])

    # ---- helpers ----
    def _embed(self, prompts: list[str]) -> list[Any]:
        """Unit vectors, in the order given. Texts seen before are not calculated again."""
        found = {p: self._known[p] for p in prompts if p in self._known}
        missing = sorted({p for p in prompts if p not in found}, key=len)      # similar lengths together
        for i in range(0, len(missing), BATCH):
            batch = missing[i:i + BATCH]
            found.update(zip(batch, self._run(batch)))
        for p in prompts:
            self._known[p] = found[p]
            self._known.move_to_end(p)
        while len(self._known) > REMEMBER:
            self._known.popitem(last=False)
        return [found[p] for p in prompts]

    def _run(self, prompts: list[str]) -> Any:
        import numpy as np

        if self._session is None:
            self._load()
        encoded = self._tokenizer.encode_batch(prompts)
        vectors = self._session.run(["sentence_embedding"], {
            "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
        })[0]
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def _load(self) -> None:
        try:
            import onnxruntime
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise EmbeddingError("Install onnxruntime and tokenizers to use EmbeddingGemma.") from exc
        tokenizer_file, model_file, _ = model_files()
        tokenizer = Tokenizer.from_file(tokenizer_file)
        tokenizer.enable_truncation(MAX_TOKENS)
        tokenizer.enable_padding(pad_id=0, pad_token="<pad>")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = self._threads
        self._session = onnxruntime.InferenceSession(model_file, options, providers=["CPUExecutionProvider"])
        self._tokenizer = tokenizer


def model_files(download: bool = False) -> list[str]:
    """Paths of the model's files on this computer."""
    try:
        from huggingface_hub import hf_hub_download

        return [hf_hub_download(REPO, name, revision=REVISION, local_files_only=not download) for name in FILES]
    except ImportError as exc:
        raise EmbeddingError("Install huggingface-hub to use EmbeddingGemma.") from exc
    except Exception as exc:
        if download:
            raise EmbeddingError(f"Could not download EmbeddingGemma: {exc}") from exc
        raise EmbeddingError(
            "EmbeddingGemma is not on this computer yet. Download it once (about 330 MB) with:\n"
            "    python -m prism.embedding") from exc


if __name__ == "__main__":
    os.environ["HF_HUB_OFFLINE"] = "0"             # importing PRISM's Laya module turns downloads off
    try:
        print("EmbeddingGemma is ready:", os.path.dirname(model_files(download=True)[0]))
    except EmbeddingError as error:
        raise SystemExit(str(error))
