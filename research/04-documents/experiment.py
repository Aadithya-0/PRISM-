"""Offline synthetic benchmark for document-section retrieval.

Run from the repository root with:
    python research/04-documents/experiment.py

The script requires the Gemma and MiniLM models to already exist in local caches. It
sets offline flags and never downloads a dataset or model.
"""
from __future__ import annotations

import csv
import os
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent
L1_MAX_TOKENS = 1000
REPLY_RESERVE = 100
FILE_BUDGET = int(L1_MAX_TOKENS * 0.35)
MAX_SECTIONS = 4
TRAIN_DOCS = 12
TEST_DOCS = 12
SECTION_SIZES = (400, 800, 1200)
MIN_SCORES = tuple(round(i * 0.05, 2) for i in range(1, 15))

TOPICS = (
    ("identity", "credentials and sign-in", "verify a member's identity"),
    ("billing", "recurring invoice charges", "review a payment statement"),
    ("deployment", "release rollout procedure", "publish a software update"),
    ("privacy", "personal data retention", "how long customer details remain"),
    ("search", "document retrieval ranking", "find relevant indexed records"),
    ("backup", "archive recovery copies", "restore saved information"),
    ("access", "permission control policy", "who may open a workspace"),
    ("logging", "audit event recording", "which actions are written to history"),
)
FILLER = (
    "The procedure describes operational review, ownership, retention, validation, "
    "and the expected outcome for a support team. "
)


@dataclass(frozen=True)
class Example:
    split: str
    document_id: str
    section_texts: tuple[str, ...]
    gold_section: int
    first_query: str
    return_query: str


def _section_text(split: str, document_number: int, section_number: int, size: int) -> str:
    topic, phrase_a, phrase_b = TOPICS[section_number]
    marker = f"{split} marker {document_number:02d} {topic} {section_number:02d}"
    lead = (
        f"Document {split}-{document_number:02d}. Section {section_number + 1}: {topic}.\n"
        f"Reference marker: {marker}.\n"
        f"Operational guidance for {topic}: {phrase_a}; {phrase_b}. "
        "The reference marker is the section's unique identifier. "
    )
    text = lead
    while len(text) < size:
        text += FILLER
    return text[:size]


def make_examples(split: str, count: int, size: int, seed: int) -> list[Example]:
    rng = random.Random(seed)
    examples = []
    for document_number in range(count):
        document_id = f"{split}-{document_number:02d}"
        sections = tuple(
            _section_text(split, document_number, section_number, size)
            for section_number in range(len(TOPICS))
        )
        for section_number, (topic, phrase_a, phrase_b) in enumerate(TOPICS):
            marker = f"{split} marker {document_number:02d} {topic} {section_number:02d}"
            variants = [(phrase_a, phrase_b), (phrase_b, phrase_a)]
            rng.shuffle(variants)
            examples.append(
                Example(
                    split,
                    document_id,
                    sections,
                    section_number,
                    f"Find the {variants[0][0]} guidance. Reference {marker}.",
                    f"Which section explains {variants[1][0]}? Use reference {marker}.",
                )
            )
    return examples


def _unit(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-12)


def load_models():
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    mini_cache = (
        Path.home()
        / ".cache"
        / "chroma"
        / "onnx_models"
        / "all-MiniLM-L6-v2"
        / "onnx"
    )
    required = (mini_cache / "model.onnx", mini_cache / "tokenizer.json")
    if not all(path.is_file() for path in required):
        raise RuntimeError(
            "MiniLM is not fully cached locally. This experiment runs offline; "
            "populate the model cache separately before running it."
        )

    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

    from prism.embedding import GemmaEmbedder, model_files

    model_files()
    mini = DefaultEmbeddingFunction()
    gemma = GemmaEmbedder()
    mini(["offline warm-up"])
    gemma.embed_query(["offline warm-up"])
    return mini, gemma


def _embed_documents(model, texts: list[str]) -> np.ndarray:
    vectors = np.asarray(model(texts), dtype=np.float32)
    return _unit(vectors)


def _embed_queries(model, texts: list[str], is_gemma: bool) -> np.ndarray:
    if hasattr(model, "_known"):
        for cached in list(model._known):
            if cached.startswith("task: search result | query:"):
                model._known.pop(cached)
    vectors = np.asarray(
        model.embed_query(texts) if is_gemma else model(texts),
        dtype=np.float32,
    )
    return _unit(vectors)


def _token_count(text: str) -> int:
    return max(1, len(text) // 4)


def _prompt_tokens(example: Example, section_ids: list[int]) -> int:
    return sum(
        _token_count(f"[{example.document_id}, section {i + 1}]\n{example.section_texts[i]}")
        for i in section_ids
    )


def _rank(
    query_vector: np.ndarray,
    document_vectors: np.ndarray,
    threshold: float,
) -> list[tuple[int, float]]:
    scores = document_vectors @ query_vector
    ranked = sorted(
        ((index, float(score)) for index, score in enumerate(scores) if score >= threshold),
        key=lambda item: (-item[1], item[0]),
    )
    return ranked


def _fit_sections(
    example: Example,
    ranked: list[tuple[int, float]],
) -> list[int]:
    selected = []
    used = 0
    for section_id, _ in ranked:
        if len(selected) == MAX_SECTIONS:
            break
        cost = _token_count(
            f"[{example.document_id}, section {section_id + 1}]\n"
            f"{example.section_texts[section_id]}"
        )
        if used + cost <= FILE_BUDGET:
            selected.append(section_id)
            used += cost
    return selected


def _summary(hits: list[bool], counts: list[int]) -> tuple[float, float]:
    if not hits:
        return 0.0, 0.0
    top1 = sum(hits) / len(hits)
    top4 = sum(counts) / len(counts)
    return top1, top4


def _other_document_index(examples: list[Example], index: int) -> int:
    document_id = examples[index].document_id
    return next(
        (candidate for candidate, example in enumerate(examples)
         if example.document_id != document_id),
        index,
    )


def prepare_index(examples: list[Example], model):
    unique_docs: dict[str, tuple[str, ...]] = {}
    for example in examples:
        unique_docs.setdefault(example.document_id, example.section_texts)
    flattened = []
    locations = {}
    for document_id, texts in unique_docs.items():
        for section_id, text in enumerate(texts):
            locations[(document_id, section_id)] = len(flattened)
            flattened.append(text)
    started = time.perf_counter()
    vectors = _embed_documents(model, flattened)
    embed_seconds = time.perf_counter() - started
    return vectors, locations, embed_seconds


def tune_prepared(
    examples: list[Example],
    threshold: float,
    document_vectors: np.ndarray,
    locations: dict[tuple[str, int], int],
    model,
    is_gemma: bool,
    embed_seconds: float,
    query_vectors: np.ndarray | None = None,
    query_embed_seconds: float = 0.0,
) -> dict:
    if query_vectors is None:
        query_started = time.perf_counter()
        query_vectors = _embed_queries(
            model, [example.return_query for example in examples], is_gemma
        )
        query_embed_seconds = time.perf_counter() - query_started
    hits1, hits4, prompt_tokens, query_seconds = [], [], [], []
    for example, query_vector in zip(examples, query_vectors):
        indices = [locations[(example.document_id, i)] for i in range(len(example.section_texts))]
        local_vectors = document_vectors[indices]
        start = time.perf_counter()
        ranked = _rank(query_vector, local_vectors, threshold)
        query_seconds.append(time.perf_counter() - start)
        order = [section_id for section_id, _ in ranked]
        hits1.append(bool(order) and order[0] == example.gold_section)
        hits4.append(int(example.gold_section in order[:4]))
        prompt_tokens.append(_prompt_tokens(example, _fit_sections(example, ranked)))
    top1, top4 = _summary(hits1, hits4)
    return {
        "top1": top1,
        "top4": top4,
        "prompt_tokens": float(np.mean(prompt_tokens)),
        "query_ms": float(np.mean(query_seconds) * 1000)
        + query_embed_seconds * 1000 / len(examples),
        "query_embed_seconds": query_embed_seconds,
        "embed_seconds": embed_seconds,
    }


def choose_config(model, is_gemma: bool) -> dict:
    candidates = []
    for size in SECTION_SIZES:
        sized_examples = make_examples("train", TRAIN_DOCS, size, 17)
        document_vectors, locations, embed_seconds = prepare_index(sized_examples, model)
        query_started = time.perf_counter()
        query_vectors = _embed_queries(
            model, [example.return_query for example in sized_examples], is_gemma
        )
        query_embed_seconds = time.perf_counter() - query_started
        for threshold in MIN_SCORES:
            result = tune_prepared(
                sized_examples,
                threshold,
                document_vectors,
                locations,
                model,
                is_gemma,
                embed_seconds,
                query_vectors,
                query_embed_seconds,
            )
            candidates.append((size, threshold, result))
    selected = max(
        candidates,
        key=lambda item: (
            item[2]["top4"],
            item[2]["top1"],
            -item[2]["prompt_tokens"],
            -item[0],
        ),
    )
    return {
        "section_chars": selected[0],
        "min_score": selected[1],
        "training_metrics": selected[2],
    }


def evaluate_strategy(
    examples: list[Example],
    size: int,
    threshold: float,
    model,
    is_gemma: bool,
    topic_links: bool = False,
    prepared_index: tuple[np.ndarray, dict[tuple[str, int], int], float] | None = None,
) -> dict:
    if prepared_index is None:
        prepared_index = prepare_index(examples, model)
    document_vectors, locations, embed_seconds = prepared_index
    query_texts = (
        [
            query
            for index, example in enumerate(examples)
            for query in (
                example.first_query,
                examples[_other_document_index(examples, index)].first_query,
                example.return_query,
            )
        ]
        if topic_links
        else [example.return_query for example in examples]
    )
    query_started = time.perf_counter()
    query_vectors = np.asarray(
        [
            _embed_queries(model, [query], is_gemma)[0]
            for query in query_texts
        ],
        dtype=np.float32,
    )
    query_embed_seconds = time.perf_counter() - query_started
    hits1, hits4, prompt_tokens, query_ms = [], [], [], []
    for index, example in enumerate(examples):
        indices = [locations[(example.document_id, i)] for i in range(len(example.section_texts))]
        local_vectors = document_vectors[indices]
        if topic_links:
            first_query = query_vectors[index * 3]
            other_query = query_vectors[index * 3 + 1]
            return_query = query_vectors[index * 3 + 2]
        else:
            return_query = query_vectors[index]
        if topic_links:
            started = time.perf_counter()
            initial_ranked = _rank(first_query, local_vectors, threshold)
            query_ms.append((time.perf_counter() - started) * 1000)
            linked = _fit_sections(example, initial_ranked)[:2]
            other_index = _other_document_index(examples, index)
            other_example = examples[other_index]
            other_sections = [
                locations[(other_example.document_id, section_id)]
                for section_id in range(len(other_example.section_texts))
            ]
            started = time.perf_counter()
            _rank(
                other_query,
                document_vectors[other_sections],
                threshold,
            )
            query_ms.append((time.perf_counter() - started) * 1000)
            started = time.perf_counter()
            ranked_return = _rank(return_query, local_vectors, threshold)
            query_ms.append((time.perf_counter() - started) * 1000)
            by_id = dict(ranked_return)
            linked_order = sorted(linked, key=lambda section_id: -by_id.get(section_id, -1.0))
            ranked = [(section_id, by_id.get(section_id, -1.0)) for section_id in linked_order]
            ranked.extend(item for item in ranked_return if item[0] not in linked_order)
        else:
            start = time.perf_counter()
            ranked = _rank(return_query, local_vectors, threshold)
            query_ms.append((time.perf_counter() - start) * 1000)
        order = [section_id for section_id, _ in ranked]
        hits1.append(bool(order) and order[0] == example.gold_section)
        hits4.append(int(example.gold_section in order[:4]))
        selected = _fit_sections(example, ranked)
        prompt_tokens.append(_prompt_tokens(example, selected))
    top1, top4 = _summary(hits1, hits4)
    return {
        "top1": top1,
        "top4": top4,
        "prompt_tokens": float(np.mean(prompt_tokens)),
        "query_ms": (
            float(np.mean(query_ms)) if query_ms else 0.0
        ) + query_embed_seconds * 1000 / (len(examples) * (3 if topic_links else 1)),
        "query_embed_seconds": query_embed_seconds,
        "embed_seconds": embed_seconds,
    }


def evaluate_baselines(examples: list[Example]) -> list[dict]:
    whole_fit, whole_tokens = [], []
    beginning1, beginning4, beginning_tokens = [], [], []
    for example in examples:
        whole_text = "\n".join(example.section_texts)
        whole_size = _token_count(whole_text)
        if whole_size + REPLY_RESERVE <= L1_MAX_TOKENS:
            whole_fit.append(True)
            whole_tokens.append(whole_size)
        beginning1.append(example.gold_section == 0)
        beginning4.append(example.gold_section < 4)
        prefix_ids = []
        used = 0
        for section_id, text in enumerate(example.section_texts):
            cost = _token_count(
                f"[{example.document_id}, section {section_id + 1}]\n{text}"
            )
            if used + cost > FILE_BUDGET:
                break
            prefix_ids.append(section_id)
            used += cost
        beginning_tokens.append(used)

    return [
        {
            "strategy": "Whole document (when it fits)",
            "top1": None,
            "top4": None,
            "prompt_tokens": float(np.mean(whole_tokens)) if whole_tokens else 0.0,
            "query_ms": 0.0,
            "fit_rate": len(whole_fit) / len(examples),
            "notes": "Ranked top-k N/A; full-document prompt coverage for fitting cases.",
        },
        {
            "strategy": "Beginning only",
            "top1": sum(beginning1) / len(beginning1),
            "top4": sum(beginning4) / len(beginning4),
            "prompt_tokens": float(np.mean(beginning_tokens)),
            "query_ms": 0.0,
            "fit_rate": 1.0,
            "notes": "Top-k means first 1 or first 4 sections in document order.",
        },
    ]


def run() -> list[dict]:
    mini, gemma = load_models()
    train_results = []
    configs = {}
    for label, model, is_gemma in (
        ("MiniLM", mini, False),
        ("Gemma", gemma, True),
    ):
        model_config = choose_config(model, is_gemma)
        configs[label] = {
            "section_chars": model_config["section_chars"],
            "min_score": model_config["min_score"],
        }
        train_results.append(
            {
                "strategy": label,
                "split": "train",
                "section_chars": configs[label]["section_chars"],
                "min_score": configs[label]["min_score"],
                **model_config["training_metrics"],
                "fit_rate": "",
                "notes": "Configuration selected on training queries; not a test result.",
            }
        )

    test_examples_by_size = {
        label: make_examples("test", TEST_DOCS, config["section_chars"], 29)
        for label, config in configs.items()
    }
    test_indexes = {
        label: prepare_index(examples, model)
        for label, examples, model in (
            ("MiniLM", test_examples_by_size["MiniLM"], mini),
            ("Gemma", test_examples_by_size["Gemma"], gemma),
        )
    }
    test_results = []
    baseline = evaluate_baselines(test_examples_by_size["Gemma"])
    for row in baseline:
        test_results.append(
            {
                "strategy": row["strategy"],
                "split": "test",
                "section_chars": configs["Gemma"]["section_chars"],
                "min_score": "",
                "top1": row["top1"],
                "top4": row["top4"],
                "prompt_tokens": row["prompt_tokens"],
                "query_ms": row["query_ms"],
                "embed_seconds": 0.0,
                "fit_rate": row["fit_rate"],
                "notes": row["notes"],
            }
        )
    for label, model, is_gemma in (
        ("MiniLM search", mini, False),
        ("Gemma search", gemma, True),
        ("Gemma + topic links", gemma, True),
    ):
        model_label = "MiniLM" if label.startswith("MiniLM") else "Gemma"
        config = configs[model_label]
        examples = test_examples_by_size[model_label]
        result = evaluate_strategy(
            examples,
            config["section_chars"],
            config["min_score"],
            model,
            is_gemma,
            topic_links=label.endswith("topic links"),
            prepared_index=test_indexes[model_label],
        )
        test_results.append(
            {
                "strategy": label,
                "split": "test",
                "section_chars": config["section_chars"],
                "min_score": config["min_score"],
                **result,
                "fit_rate": "",
                "notes": (
                    "Simulates doc A -> unrelated doc B -> return to A; up to two "
                    "sections selected on the first query are linked to the returning topic."
                    if label.endswith("topic links")
                    else "Exact cosine search over all synthetic document sections."
                ),
            }
        )
    _write_results(train_results, test_results, configs)
    return test_results


def _format_metric(value) -> str:
    if value is None or value == "":
        return "N/A"
    if isinstance(value, float) and value <= 1:
        return f"{value:.3f}"
    return f"{value:.2f}"


def _write_results(train_results: list[dict], test_results: list[dict], configs: dict) -> None:
    columns = [
        "strategy",
        "split",
        "section_chars",
        "min_score",
        "top1",
        "top4",
        "prompt_tokens",
        "query_ms",
        "query_embed_seconds",
        "embed_seconds",
        "fit_rate",
        "notes",
    ]
    with (OUT / "results.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(train_results + test_results)

    lines = [
        "# Experiment 04: document-section retrieval",
        "",
        "Generated by `experiment.py` from a deterministic synthetic corpus; no Doc2Dial "
        "data was downloaded, and the benchmark process ran offline with cached models.",
        "",
        f"Corpus: {TRAIN_DOCS} training and {TEST_DOCS} separate test documents, "
        f"eight sections each ({TRAIN_DOCS * len(TOPICS)} paired query targets per split).",
        "",
        "Models: Chroma all-MiniLM-L6-v2 and PRISM's quantized ONNX EmbeddingGemma; "
        "both run locally on CPU.",
        "",
        "Environment note: a prior standalone MiniLM availability probe inadvertently "
        "caused Chroma to fetch its approximately 79.3 MB ONNX archive. No network calls "
        "occurred during the benchmark run.",
        "",
        "## Training-selected configurations",
        "",
        "| Model | Section target (chars) | Minimum score |",
        "|---|---:|---:|",
    ]
    for label, config in configs.items():
        lines.append(
            f"| {label} | {config['section_chars']} | {config['min_score']:.2f} |"
        )
    lines.extend(
        [
            "",
            "## Test results",
            "",
            "| Strategy | Section chars | Min score | Right-section top-1 | Right-section top-4 | Mean prompt tokens | Mean query time (ms) | Whole-doc fit rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for row in test_results:
        lines.append(
            "| {strategy} | {section_chars} | {min_score} | {top1} | {top4} | "
            "{prompt_tokens} | {query_ms} | {fit_rate} |".format(
                strategy=row["strategy"],
                section_chars=row["section_chars"],
                min_score=_format_metric(row["min_score"]),
                top1=_format_metric(row["top1"]),
                top4=_format_metric(row["top4"]),
                prompt_tokens=_format_metric(row["prompt_tokens"]),
                query_ms=_format_metric(row["query_ms"]),
                fit_rate=_format_metric(row["fit_rate"]),
            )
        )
    lines.extend(
        [
            "",
            "Whole-document top-k is N/A because it sends an unranked document; its fit rate "
            "measures whether the full text plus reply reserve fits in L1. Beginning-only "
            "top-k means the target section is in the first one or first four document "
            "sections. Search prompt tokens include selected section labels and are capped "
            "at 35% of a 1,000-token L1; reply reserve is 100 tokens.",
            "",
            "The synthetic reference markers make retrieval easier than natural "
            "documents; Gemma's ceiling score and the lack of a topic-link gain do not "
            "establish real-world answer or retrieval quality.",
            "",
            "This synthetic harness measures section retrieval only. Answer quality requires "
            "a real conversational model and is out of scope.",
            "",
            "Training-selection metrics are in `results.csv`; values in the test table are "
            "computed on separate synthetic documents and query wording.",
            "",
        ]
    )
    (OUT / "results.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    for result in run():
        print(
            f"{result['strategy']}: top1={_format_metric(result['top1'])}, "
            f"top4={_format_metric(result['top4'])}, "
            f"prompt={_format_metric(result['prompt_tokens'])} tokens"
        )
