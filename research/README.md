# PRISM research record

Why PRISM works the way it does: what we tested, what we measured and what we decided.

**Start here:** [Why PRISM should use Gemma search](why-gemma-search.md), a summary of experiments 01 to 03.

## Experiments

| # | What it justifies | Question | Status |
|---|---|---|---|
| [01](01-topic-picking/report.md) | Using search, not Laya, to find old topics | How should PRISM decide between an old, the same and a new topic? | Done, small set. Laya's follow-up gain was not confirmed by 02 |
| [02](02-embedding-models/report.md) | Which embedding model does the searching, and whether Laya is needed | MiniLM or EmbeddingGemma, and does Laya add anything, on public conversations? | Done, public data |
| [03](03-new-or-same-topic/report.md) | The limit that separates the same topic from a new one, and leaving Laya out | Can PRISM spot a clear change of topic, using joined TopiOCQA conversations? | Done. TIAGE (gradual changes) not run yet |

## What each test is good for

| Test | Old topic | Same or new topic |
|---|---|---|
| TopiOCQA | Good | Weak: "new" topics are often closely related |
| LongMemEval | Good, in long histories | Not tested |
| Our own 124 messages | Fair, small | Fair, small |
| Joined TopiOCQA | Not its purpose | Good for clear changes |
| TIAGE (not run yet) | Not its purpose | Made for gradual changes |

## Decisions

| Date | Decision | Evidence | Status |
|---|---|---|---|
| 2026-12-26 | Pick old topics by topic card similarity, not Laya | 01, 02 | Built on branch `gemma-search` |
| 2026-12-26 | Use EmbeddingGemma instead of MiniLM, with its own limits (start at 0.25 to return, 0.10 to stay) | 02 | Built on branch `gemma-search`; stay limit replaced below |
| 2026-12-26 | Keep Laya for follow-ups | 01 | Withdrawn: 02 and 03 found no gain |
| 2026-12-26 | Raise the stay limit from 0.10 to 0.14 | 03 | Built on branch `gemma-search` |
| 2026-12-26 | Don't add Laya or a pointing-word rule for same or new | 03 | Decided: no clear gain |

## Open questions

- How to handle gradual topic changes. Clear changes work (03), small steps mostly stay on the same topic. Next: TIAGE, plus 5 to 10 labelled chats from the team.
- Whether better retrieval gives better answers. Needs a real model (LongMemEval answers).

## Rules for this folder

1. One numbered folder per experiment: `report.md`, `analyse.py`, `data/`, `scripts/`.
2. Every number in a report comes from running `analyse.py` on `data/`.
3. Choose limits on one set of messages and report on another. If that wasn't done, say so.
4. Record failed ideas and weaknesses too.
5. Don't copy dataset text here. TopiOCQA is CC BY-NC-SA 4.0 and LongMemEval is MIT; cite both. The downloads are in `.prism/datasets/`, which git ignores.
