# PRISM L4: documents as managed memory

**Status:** planned 2026-12-26, not started. Nothing here is built until the user asks for it.

**Unfinished draft:** an early, untested version is in the working folder on the `l4-files` branch, uncommitted: new `prism/files.py`, and edits to `chat.py`, `context_manager.py`, `sessions.py`, `prism/__init__.py`, `deciders/rag.py`, `storage/l4.py` and `storage/store.py`. It stores files per chat, which this plan replaces with a shared library. Two known fixes it still needs: don't search with the previous question when the topic just changed, and don't treat phrases like "the login file" as "this file".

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
- Packages go into the project's `.venv` on D. Before installing the OCR package, check its size, licence, and that its models come with it or can be stored on D.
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
- Rework the uncommitted draft on `l4-files`. Keep its search, section labels, budget handling in `context_manager.py` and chat commands. Replace its one-collection-per-chat storage with the library.
- Files: `prism/files.py`, new `prism/storage/library.py`, `prism/readers.py`, `context_manager.py`, `sessions.py`, `chat.py`, `storage/l4.py`.
- Done when: a fact deep in a long PDF reaches the prompt with its page; the prompt never exceeds L1; a file not attached to a chat never appears in it; an interrupted upload leaves nothing half-stored.

**Phase 2: topic links and file cards**
- Files: `storage/store.py`, `context_manager.py`, `files.py`, `deciders/llm.py` (a file prompt next to `CARD_PROMPT`).
- Done when: returning to a topic brings back its sections, also after a restart; "what is this file about?" gets the card.

**Phase 3: Word, Excel/CSV and scanned PDFs**
- Done when: each type gives correct text and location on sample files; damaged, empty and password-protected files give a clear message.

**Phase 4: long pastes**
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
