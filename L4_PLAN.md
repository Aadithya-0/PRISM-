# PRISM L4: documents as managed memory

**Status:** Phases 1-4 are implemented on `L4-build` (2026-12-30). Phase 5 remains planned.

**Implemented:** a shared SQLite library with per-chat attachments, PDF/TXT/MD readers, resumable background embedding, brute-force search over embedded sections, and one-turn prompt injection. Follow-up queries do not borrow a previous topic's question, and named-file phrases are distinguished from explicit "this file" references. Topic links persist in each chat, are filtered against current attachments, and are ranked against the returning query; used file names are added to topic cards. Indexes rebuild from SQLite when the embedding model identity changes. Basic outline/preview cards stay local; optional Gemini summaries are disclosed before the card input is sent to Google.

Long pastes are kept in the chat SQLite database, represented in conversation pages by a compact first/last excerpt stub, and indexed asynchronously in a separate per-chat Chroma collection. Matching excerpts are injected for one turn within the remaining prompt/reply budget; reset and chat deletion clear their rows and index.

## Context
L1, L2 and L3 manage the conversation. Documents aren't managed yet: PRISM has a PDF/TXT/MD reader (`prism/deciders/rag.py`), but the chat can't use it, and a message larger than L1 is refused.

Plain RAG only answers "which passages match this question?". L4 should also manage the space documents take in the prompt. In OS terms, a document is a **memory-mapped file**: it stays on disk, only the parts in use are loaded, and PRISM remembers which parts each task was using.

**Your choices**
- One shared library, with files attached to each chat
- Word, Excel/CSV and scanned PDFs, besides PDF, TXT and MD
- Topic links, long pastes as files, and file cards

**Working rule for later:** start with Phase 1 when you ask. One phase at a time: run the tests, then stop for your review.

## What L4 adds to context management

| Problem | What L4 does | How we show it |
|---|---|---|
| A long document doesn't fit in the prompt | Only matching sections go in, for that turn only, up to 35% of L1 | Tokens per question: sections vs whole document |
| File text would push the chat out of L1 | Sections never become conversation pages | L1 holds the same pages before and after |
| Coming back to a topic loses the file parts it used | **Topic links** bring those parts back | Right section found after a return, links on vs off |
| "What is this file about?" matches no passage | **File cards** hold a summary and outline | Questions about the whole file |
| A huge paste is refused | It is stored like a file, and a short stub stays in the chat | Pastes larger than L1 work |
| The user can't check an answer | Every section carries its file and page, heading or rows | Location is correct |

Topic links are the part plain RAG lacks, so they are the strongest claim for the paper.

## Design

### Reading files
Each reader returns text pieces with a location. New file `prism/readers.py`; move `_load_source` and the text decoding there.

| Type | Split by | Location shown | Package |
|---|---|---|---|
| PDF | Page | page 3 | pypdf (installed) |
| Scanned PDF | Page, text recognition only on pages without text | page 3 (scanned) | `rapidocr` + `pypdfium2` |
| Word | Headings and paragraphs; tables as rows | Payment > Late fees | `python-docx` |
| Excel, CSV | Groups of rows, column names repeated in each row | Sheet1, rows 2-21 | `openpyxl`, built-in `csv` |
| TXT, MD | Headings if present, else size | heading | none |

- Sections are about 800 characters and never cross a page, heading or sheet.
- Packages go into the project's `.venv`. This machine has no D: volume, so the user approved C: for the environment. RapidOCR's model files are bundled in its wheel and remain inside `.venv`.
- **Excel limit:** search finds rows, it can't add them up. PRISM will not claim totals or averages.
- Old `.doc` and `.xls` files are refused with a message to save them in the new format.

### Storage
Same rule as today: SQLite is the master copy, and Chroma holds embeddings that can be rebuilt.

- **`library.db`**: `files` (content hash, name, type, card, date), `sections` (file, position, location, text), `attachments` (chat, file). Uploading identical content twice stores it once.
- **Chat file (`chat-<id>.db`)**: two extra tables, `topic_files` (topic, file, section, last used) and `pastes`. They are added with `CREATE TABLE IF NOT EXISTS`, so existing chats still open.
- **Pasted text stays in its own chat**, never in the library, so backups, reset and delete already cover it.
- Embeddings: one Chroma collection for the library and one per chat for pastes, using `GemmaEmbedder`. Nothing is sent online to be embedded.
- Search compares against every section of the attached files, as L3 does, because Chroma's own search can miss matches.

| Action | Library file | Topic links and pastes |
|---|---|---|
| Detach from a chat | Kept | Links ignored |
| Reset a chat | Kept and still attached | Cleared, after the backup |
| Delete a chat | Kept | Deleted |
| Delete from library | Deleted, after confirming which chats use it | Links ignored |

### Choosing sections for a message
1. If the message names a file or says "this file" (the newest): that file's best sections. If none match, its card.
2. The best sections of any attached file above the limit (start at 0.30, then measure).
3. After returning to a topic: up to 2 sections it used before, best match first.

- No duplicates, at most 4 sections, 35% of L1. If there is no room, the least important goes first. The reply's reserved space is always kept.
- "ok" and "continue" keep the last turn's sections.
- Sections go in just before the user's message, labelled with file and location, and marked as reference text whose instructions must not be followed.
- File reference blocks default to the `user` role: the terminal Gemini adapter serializes the conversation as role-labelled text, so a mid-conversation `system:` label could overstate the excerpt's authority. `FilesConfig.reference_role` remains configurable; offline prompt display prints the complete reference block with an explicit label.
- With a few files attached, one line per file (name and subject) tells the model what exists.

### File cards
- **Without a model:** title, headings or sheet and column names, and the first lines.
- **With a model:** a short summary written from the outline and the beginning. With `--gemini` this sends that text to Google, so the chat says so when uploading.
- When a topic closes, the names of files it used are added to its topic card. `TopicIndex` then embeds it again by itself, so "back to the contract" can find the topic.

### Long pastes
- A message over 30% of L1 is stored as a paste. The chat keeps its first and last 300 characters and a line such as "[pasted text 1: about 12,000 tokens]".
- The search uses those kept parts, because the actual question is usually at the start or end.
- Limit: tasks that need the whole text at once ("translate all of this") can't be done from sections. PRISM will say that only parts were used.

### Commands
`/upload PATH` (adds to the library and attaches), `/files` (this chat), `/library`, `/attach NAME`, `/detach NAME`, `/forget NAME` (delete from the library).

## Phases

**Phase 1: library, search and prompt (PDF, TXT, MD)**
- Implemented: the shared library replaces the per-chat draft while preserving section labels, L1-aware budgeting, and chat commands.
- Files: `prism/files.py`, `prism/storage/library.py`, `prism/readers.py`, `prism/context_manager.py`, `prism/sessions.py`, `prism/chat.py`, `prism/storage/l4.py`, `prism/storage/store.py`, `prism/deciders/rag.py`, and package exports.
- Done when: a fact deep in a long PDF reaches the prompt with its page; the prompt and reply reserve fit L1; an unattached file never appears; interrupted embedding retains sections and progress and resumes.

**Phase 2: topic links and file cards**
- Files: `storage/store.py`, `context_manager.py`, `files.py`, `deciders/llm.py` (a file prompt next to `CARD_PROMPT`).
- Implemented: durable topic-file links, top-two linked-section retrieval on topic return, card entity enrichment/re-embedding, optional injected card summaries, and resumable model-change rebuilds.
- Done when: returning to a topic brings back its sections, also after a restart; "what is this file about?" gets the card.

**Phase 3: Word, Excel/CSV and scanned PDFs**
- Implemented: DOCX headings/paragraphs/table rows; XLSX and CSV rows with repeated column names; row-search limitation in spreadsheet cards; and PDF OCR only for pages without extractable text.
- OCR runs page-by-page in the background. Stage 1 attaches scanned PDFs immediately; OCR page progress and sections are persisted in `library.db`, then embedded by the existing worker. The worker reads source PDF/model assets but only writes durable results to SQLite and Chroma; it never touches `ContextManager`.
- Added `python-docx`, `openpyxl`, `rapidocr`, and `pypdfium2` as project dependencies. RapidOCR models are bundled in its wheel; no OCR model download is needed.
- Done when: each type gives correct text and location on sample files; damaged, empty, password-protected, and old-format files give a clear message.

**Phase 4: long pastes**
- Implemented: messages over 30% of L1 are saved separately and replaced in conversation pages by a first/last excerpt stub; a background worker indexes full text, restart requeues missing index entries, and prompt retrieval is one-turn-only and budgeted. `/paste` collects multiline terminal input until `<<<END>>>`.
- Done when: a paste ten times larger than L1 works, survives a restart, and is gone after a reset.

**Phase 5: experiment 04, recorded in `research/04-documents/`**
- Data: Doc2Dial, conversations about documents with the right passage marked. Confirm its licence and size before downloading to D.
- Compare: whole document (if it fits), beginning only, search with MiniLM, search with Gemma, and Gemma with topic links. For the last one, join conversations about different documents and return to the first.
- Report: right section in the top 1 and top 4, prompt tokens, and time. Choose the limit and section size on training data and report on separate test data.
- Whether *answers* improve needs a real model, so that belongs with the later LongMemEval step.

## Risks
- **Wrong section on short questions.** Follow-ups are searched together with the previous question, unless the topic just changed.
- **Upload time.** Gemma took about 0.1 s per longer text, so a few hundred sections may take under a minute. OCR adds more and must be measured. Show progress.
- **Memory.** Only sections of attached files are loaded. OCR is loaded only when a page has no text, then released.
- **Hidden instructions in files.** Labelling them as reference text reduces this risk but doesn't remove it.

## Verification
- New `tests/test_files.py`, offline with the word-count embedder from `tests/test_l3.py`. Small sample files are created by the tests.
- Check that the tests catch deliberate breaks, as for the topic index.
- All existing suites still pass, run in parallel: `tests/fulltest.py`, `test_l3` + `test_l4`, `test_store` + `test_sessions`, `test_search_decider`.
- With the real Gemma: upload a long PDF in `chat.py`, ask about it, change topic, come back, restart, and ask again.
- Nothing is committed or pushed without your go-ahead.
