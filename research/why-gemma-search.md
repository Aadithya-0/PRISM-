# Why PRISM should use Gemma search instead of Laya or MiniLM

**Date:** 2026-12-26. Based on [experiment 01](01-topic-picking/report.md) and [experiment 02](02-embedding-models/report.md).

## Summary
PRISM's main task here is to recognise when a message needs an earlier, closed topic, and to find the right one.

- **Search is better than Laya at this.** Gemma ranked the right old topic first in 120 of 126 cases, against 91 for Laya as PRISM uses it.
- **Gemma is better than MiniLM,** mainly when a question needs several old chats: it found all of them in its top 5 for 38 of 40 questions, against 31.
- **Laya is not needed for picking topics.** It stays useful as a comparison method in this research.

## What was compared

| Method | What it does |
|---|---|
| Laya | A decision model. Answers a yes/no question about each old topic separately |
| Larger Laya | Picks from all topics in one question |
| MiniLM (all-MiniLM-L6-v2) | An embedding model. Scores how close two texts are in meaning |
| Gemma (embeddinggemma-300m, 8-bit) | A larger embedding model, used with its search prompts |

| Data | Amount | Who wrote it |
|---|---|---|
| TopiOCQA | 205 test conversations, 2,135 messages, 126 of them returning to an old topic | People, for research |
| LongMemEval-S | 40 questions, each searching about 240 user messages | A public benchmark |
| Our own set | 124 messages | Claude, the AI assistant used in development |

Each method's limits were chosen on separate TopiOCQA training conversations. Ranges in brackets are 95% ranges.

## 1. Does it find the right closed topic?
TopiOCQA, all 126 messages that return to an old topic:

| Method | Ranked first | In the top 2 |
|---|---|---|
| Laya | 91 (72%) | 117 (93%) |
| Larger Laya, all topics at once | 108 (86%) | 120 (95%) |
| MiniLM | 118 (94%) | 126 (100%) |
| **Gemma** | **120 (95%)** | **126 (100%)** |

With three or more old topics to choose from (32 cases), the right one ranked first 13 times with Laya, 25 with the larger Laya, and 27 with both MiniLM and Gemma.

Gemma's lead for ranking first:
- over Laya: 23 points (+15 to +32)
- over the larger Laya: 10 points (+2 to +17)
- over MiniLM: 2 points (-3 to +6), too small to count

## 2. Does it know when to go back?
How well each score separates "needs an old topic" from "doesn't", whatever limit is used. 0.5 is guessing and 1 is perfect. TopiOCQA, 366 sampled messages, counting only those with an old topic to choose:

| Laya | Larger Laya | MiniLM | Gemma |
|---|---|---|---|
| 0.640 | 0.708 | 0.829 | **0.875** |

On all 2,135 messages, with limits chosen in training:

| | MiniLM (0.06) | Gemma (0.19) |
|---|---|---|
| Returned to the right old topic | 63% | **76%** |
| Correctly didn't return | 91% | 91% |

## 3. Does it find old chats in a very long history?
LongMemEval, 40 questions with about 50 old chats each. Laya was not run here.

| | MiniLM | Gemma |
|---|---|---|
| A needed chat ranked first | 35 | 37 |
| All needed chats in the top 3 | 28 | **35** |
| All needed chats in the top 5 | 31 | **38** |
| All needed chats in the top 10 | 37 | **40** |

Gemma's lead for all needed chats in the top 5 is 17.5 points (+7.5 to +30).

## 4. Does adding Laya to search help?
Average score over old, same and new topics, on 366 messages:

| Method | Score |
|---|---|
| Laya, limits PRISM uses now | 35.2% |
| Laya, best limits | 40.3% |
| Larger Laya, best weights | 46.9% |
| MiniLM search | 52.6% |
| MiniLM search + Laya follow-up check | 51.2% |
| Gemma search | 54.5% |
| Gemma search + Laya follow-up check | 54.8% |

Laya's follow-up check changed Gemma's score by 0.0 to +0.9 points, and MiniLM's by -2.9 to -0.1.

## 5. Cost

| | Time | Memory seen during the runs |
|---|---|---|
| Laya | 3.3 s per message, one topic at a time | About 5 GB as PRISM loads it, 2.9 GB with one model |
| Larger Laya | 1.1 s per message | About 2 GB |
| MiniLM | 0.04 s per text | Not measured alone |
| Gemma | 0.03 s for a short question, about 0.1 s for longer text | About 1.5 GB |

Measured on a laptop CPU (Intel i9-11900H). Search times are for texts processed in batches; a single message on its own takes longer. Memory is approximate.

## Why Laya isn't needed
- **It answers a different kind of question.** Finding the closest topic is about similarity. Laya judges each topic alone, so its scores don't compare well between topics. Showing it all topics at once helped (91 to 108 of 126), but search still did better.
- **Better limits don't fix it.** Even at its best limits it stayed behind search.
- **It costs more** time and memory.

**Where Laya did help:** on our own 124 messages, its follow-up check raised "stay on the topic" from 25 to 30 of 33, mostly on replies like "why?" and "ok do that". Public data didn't confirm this. It is worth testing again on real chats.

## Why Gemma over MiniLM
- **It finds more of what is needed** when an answer is spread over several chats, which is L3's job in PRISM.
- **It separates relevant from irrelevant topics better,** so its limit is more useful.
- **It accepts longer text:** up to about 2,000 tokens, against about 256 for MiniLM.

Likely reasons are its larger size and its separate prompts for questions and documents. We didn't test these reasons.

MiniLM is still a good choice where speed or memory matters most. The two are about equal at ranking a single topic.

## Conclusion
Use Gemma both to find the closest closed topic and to search old pages in L3. Always bring in the most similar topic, so a low score can't hide it. Start the limit for going back to a topic at 0.25: 0.19 finds more real returns, and 0.30 makes fewer wrong ones.

## What this doesn't show
- **Not tested on real users.** TopiOCQA conversations are quiz-like and have few old topics each.
- **"Same" or "new" topic is unsolved.** Every method was close to guessing on TopiOCQA (0.43 to 0.57).
- **Many returns made are wrong.** At 0.19, 96 of Gemma's 274 returns were right; at 0.30, 66 of 136.
- **Answers weren't checked,** only whether the right topic or chat was found.
- **Topic cards were stand-ins:** the article title and the start of its text.
- **The 0.25 starting limit is a compromise,** and must be checked on real chats.

## Reproducing the numbers
```
python research/01-topic-picking/analyse.py
python research/02-embedding-models/analyse.py
```
Times and memory were recorded during the runs and aren't recalculated.

## Sources
- TopiOCQA: https://arxiv.org/abs/2110.00768
- LongMemEval: https://arxiv.org/abs/2410.10813
- EmbeddingGemma: https://huggingface.co/google/embeddinggemma-300m
