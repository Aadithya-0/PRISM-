# Experiment 04: document-section retrieval

This offline harness compares whole-document context (when it fits), beginning-only
context, exact section search with MiniLM, exact section search with EmbeddingGemma,
and Gemma search with persisted topic-linked sections.

## Run

From the repository root:

```powershell
.\.venv\Scripts\python.exe -B research\04-documents\experiment.py
```

The script requires the Gemma and MiniLM model files to already be available in their
local caches. It sets offline environment flags, checks the local MiniLM ONNX files, and
uses PRISM's local-only `model_files()` lookup for Gemma. It does not download data or
models. The generated `results.md` and `results.csv` are reproducible outputs and are not
used as source inputs.

## Data and method

Doc2Dial was not present locally, so this run uses a deterministic synthetic corpus:
12 training documents and 12 separate test documents, each with eight labelled sections.
Each target has a distinct marker and two differently worded query forms. No Doc2Dial
text was downloaded or copied into the repository; its licence and download size were
therefore not assessed.

Section target sizes of 400, 800, and 1,200 characters and each model's similarity
threshold are selected on the training queries only. Test queries use separate document
markers and alternate wording. Search scores every section exactly, then prompt selection
is capped at four sections and 35% of a 1,000-token L1 budget; the experiment reserves
100 tokens for the reply. Prompt-token counts include section labels. Query time includes
query embedding and exact ranking; test queries are embedded one at a time to approximate
interactive latency, and index-embedding time is reported separately in the CSV. Section
vectors are reused for Gemma search and topic-link evaluation; Gemma's query cache is
cleared between strategy measurements so query timings remain comparable.

The topic-link condition simulates conversation A about document A, an intervening
conversation about a different document, and a return to A. Up to two sections selected
on the initial query are supplied as the returning topic's prior links.

Whole-document top-k is not applicable because the document is unranked; the report
instead gives its fit rate and prompt tokens for fitting cases. Beginning-only top-k
counts whether the answer section is among the first one or first four document sections.

This is a retrieval harness, not an answer-quality evaluation. Answer quality requires a
real conversational model and remains out of scope. The unique markers make the synthetic
queries easier than natural document questions; perfect Gemma results and no topic-link
gain here do not establish real-world performance.
